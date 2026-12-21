from flask import render_template, redirect, url_for, flash, request, jsonify, make_response, session, abort
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from functools import wraps
from app import app, db, csrf
from models import User, Order, ProductType, Inventory, StockMovement, Worker, WorkerAttendance, Client, OrderItem, ColorSizeInventory, MoneyTransfer, OrderReturn, FactoryCalculation, FactoryYieldRule, FactoryReceipt, FactoryDefect, OrderDelivery, SupplierDebt, SupplierPayment, Distributor, WorkerAdvance, WorkerPayroll, StockAudit, StockAuditItem, FactoryFabricRoll
from models import Expense
from forms import LoginForm, OrderForm, ProductTypeForm, UserProfileForm, WorkerForm, AttendanceForm, AttendanceFilterForm, ClientForm, ColorSizeInventoryForm, MoneyTransferForm
from utils import generate_invoice_pdf, export_data_csv
from datetime import datetime, timedelta, date
from sqlalchemy import func, extract
import json

# Hidden accounts never appear in /users and cannot be modified via the UI.
HIDDEN_USERNAMES = {'adham'}

# Admin required decorator
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin():
            flash('You do not have permission to access this feature.', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


def can_add_required(f):
    """Allow only admins and workers — blocks view-only users from create actions."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
@login_required
def index():
    """Home page with brand overview and performance indicators"""
    # Clear welcome flag after first visit
    show_welcome = session.pop('show_welcome', False)
    from models import Expense
    
    # Calculate performance for each brand
    brands_data = {}
    
    today = datetime.utcnow().date()
    five_months_back = today.replace(day=1)
    for _ in range(5):
        five_months_back = (five_months_back - timedelta(days=1)).replace(day=1)

    for brand in ['URBRAND', 'SURVACCI', 'AZIZ']:
        # Get orders, expenses, workers for this brand
        orders = Order.query.filter_by(brand=brand).all()
        expenses = Expense.query.filter_by(brand=brand).all()
        brand_workers = Worker.query.filter(
            Worker.is_active == True,
            Worker.assigned_brand.in_([brand, 'SHARED'])
        ).all()

        # Calculate metrics
        total_revenue = sum(order.revenue for order in orders)
        total_cost = sum(order.cost for order in orders)
        total_expenses = sum(expense.amount for expense in expenses)
        total_salaries = sum(
            p.net_paid for w in brand_workers for p in (w.payrolls or [])
            if p.created_at and five_months_back <= p.created_at.date() <= today
        )
        total_profit = total_revenue - total_cost - total_expenses - total_salaries

        # Determine performance status
        if total_profit > 1000:
            status = 'winning'
            status_color = 'success'
        elif total_profit > 0:
            status = 'neutral'
            status_color = 'warning'
        else:
            status = 'losing'
            status_color = 'danger'

        brands_data[brand] = {
            'total_orders': len(orders),
            'total_revenue': total_revenue,
            'total_expenses': total_expenses,
            'total_salaries': total_salaries,
            'total_profit': total_profit,
            'workers': len(brand_workers),
            'status': status,
            'status_color': status_color
        }
    
    # Get summary data for simplified home page
    total_orders = Order.query.count()

    # Calculate total revenue and pending payments manually since they are properties
    all_orders = Order.query.all()
    total_revenue = sum(order.total_amount for order in all_orders)
    pending_payments = sum(order.remaining_amount for order in all_orders)

    total_clients = Client.query.count()

    # Total expenses + salaries (all brands, all-time)
    total_expenses = sum(e.amount for e in Expense.query.all())
    today = datetime.utcnow().date()
    five_months_back = today.replace(day=1)
    for _ in range(5):
        five_months_back = (five_months_back - timedelta(days=1)).replace(day=1)
    active_workers_all = Worker.query.filter_by(is_active=True).all()
    total_salaries = sum(
        p.net_paid for w in active_workers_all for p in (w.payrolls or [])
        if p.created_at and five_months_back <= p.created_at.date() <= today
    )

    # Money transfers in are income too — count them everywhere income is totalled
    total_transfers_in = sum(t.amount or 0 for t in MoneyTransfer.query.all())
    total_income = total_revenue + total_transfers_in

    net_profit = total_income - total_expenses - total_salaries

    # Recent orders (last 5)
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(5).all()

    # Recent transfers (last 5)
    recent_transfers = MoneyTransfer.query.order_by(MoneyTransfer.created_at.desc()).limit(5).all()

    # Outstanding supplier debts (liability — separate from expenses)
    total_supplier_debt = sum(d.outstanding for d in SupplierDebt.query.all())

    context = {
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'total_transfers_in': total_transfers_in,
        'total_income': total_income,
        'total_expenses': total_expenses,
        'total_salaries': total_salaries,
        'net_profit': net_profit,
        'total_clients': total_clients,
        'pending_payments': pending_payments,
        'recent_orders': recent_orders,
        'recent_transfers': recent_transfers,
        'brands_data': brands_data,
        'total_supplier_debt': total_supplier_debt,
    }

    return render_template('home.html', **context)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user and check_password_hash(user.password_hash, form.password.data):
            login_user(user)
            session['show_welcome'] = True
            next_page = request.args.get('next')
            return redirect(next_page + '?from=login') if next_page else redirect(url_for('index') + '?from=login')
        flash('Invalid username or password', 'danger')
    
    return render_template('login.html', form=form)

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/dashboard/<brand>')
@login_required
@admin_required
def dashboard(brand):
    from models import Expense
    if brand not in ['URBRAND', 'SURVACCI', 'AZIZ']:
        brand = 'URBRAND'

    today = datetime.utcnow().date()
    six_months_ago = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    five_months_back = today.replace(day=1)
    for _ in range(5):
        five_months_back = (five_months_back - timedelta(days=1)).replace(day=1)

    # --- Orders ---
    orders = Order.query.filter_by(brand=brand).all()
    total_revenue = sum(o.revenue for o in orders)
    total_cost = sum(o.cost for o in orders)
    pending_payments = sum(o.remaining_amount for o in orders)

    # --- Expenses for this brand ---
    expenses = Expense.query.filter_by(brand=brand).all()
    total_expenses = sum(e.amount for e in expenses)

    # --- Workers + salaries for this brand (includes SHARED workers) ---
    workers = Worker.query.filter(
        Worker.is_active == True,
        Worker.assigned_brand.in_([brand, 'SHARED'])
    ).all()
    active_workers = len(workers)
    # Salaries = ONLY money actually paid (settled payrolls) within the window — not accrued work.
    total_salaries = 0.0
    for w in workers:
        for p in (w.payrolls or []):
            if p.created_at and five_months_back <= p.created_at.date() <= today:
                total_salaries += p.net_paid

    net_profit = total_revenue - total_cost - total_expenses - total_salaries

    # --- Supplier debts (outstanding only) for this brand or SHARED ---
    supplier_debts_q = SupplierDebt.query.filter(
        (SupplierDebt.brand == brand) | (SupplierDebt.brand == 'SHARED') | (SupplierDebt.brand.is_(None))
    ).all()
    supplier_debt_outstanding = sum(d.outstanding for d in supplier_debts_q if d.outstanding > 0)
    supplier_debt_count = sum(1 for d in supplier_debts_q if d.outstanding > 0)

    # --- Stock overview (color×size cells in the right storage) ---
    storage_type = 'AZIZ' if brand == 'AZIZ' else 'SHARED'
    stock_rows = ColorSizeInventory.query.filter_by(storage_type=storage_type).all()
    total_stock_units = sum(r.quantity for r in stock_rows)
    # Group by product
    stock_by_product = {}
    for r in stock_rows:
        if not r.product_type: continue
        stock_by_product.setdefault(r.product_type_id, {
            'product': r.product_type, 'units': 0
        })
        stock_by_product[r.product_type_id]['units'] += r.quantity
    high_stock_products = sorted(
        [v for v in stock_by_product.values() if v['units'] > 50],
        key=lambda v: v['units'], reverse=True
    )[:10]
    low_stock_products = sorted(
        [v for v in stock_by_product.values() if 0 < v['units'] <= 10],
        key=lambda v: v['units']
    )[:10]

    # --- Money flow summary ---
    # In: orders revenue + money transfers (transfers don't have brand, so show only on this brand if brand=URBRAND? or include all)
    # We'll be honest: revenue is per-brand; transfers are cross-brand so we include them only on the home page total.
    money_in_brand = total_revenue
    money_out_brand = total_cost + total_expenses + total_salaries

    # --- This-month figures ---
    month_start = today.replace(day=1)
    month_revenue = sum(o.revenue for o in orders if o.date and o.date >= month_start)
    month_expenses = sum(e.amount for e in expenses if e.date and e.date >= month_start)
    month_salaries = sum(
        p.net_paid for w in workers for p in (w.payrolls or [])
        if p.created_at and month_start <= p.created_at.date() <= today
    )
    month_net = month_revenue - month_expenses - month_salaries

    # --- Monthly breakdown (last 6 months) ---
    monthly_breakdown = []
    cursor = today.replace(day=1)
    months = []
    for _ in range(6):
        months.append(cursor)
        # back one month
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    months.reverse()
    for m_start in months:
        # m_end = first day of next month
        if m_start.month == 12:
            m_end = m_start.replace(year=m_start.year + 1, month=1)
        else:
            m_end = m_start.replace(month=m_start.month + 1)
        m_rev = sum(o.revenue for o in orders if o.date and m_start <= o.date < m_end)
        m_exp = sum(e.amount for e in expenses if e.date and m_start <= e.date < m_end)
        m_sal = sum(
            p.net_paid for w in workers for p in (w.payrolls or [])
            if p.created_at and m_start <= p.created_at.date() < m_end
        )
        monthly_breakdown.append({
            'label': m_start.strftime('%b %Y'),
            'revenue': m_rev,
            'expenses': m_exp,
            'salaries': m_sal,
            'net': m_rev - m_exp - m_sal,
        })

    # --- Top selling products ---
    product_sales = {}
    for order in orders:
        for item in order.order_items:
            if item.is_custom_product:
                name = item.custom_product_name or 'Custom'
            elif item.product_type:
                name = item.product_type.name
            else:
                name = 'Unknown'
            product_sales[name] = product_sales.get(name, 0) + (item.quantity or 0)
    top_products = sorted(product_sales.items(), key=lambda x: x[1], reverse=True)[:5]

    return render_template('dashboard.html',
                         brand=brand,
                         total_revenue=total_revenue,
                         total_cost=total_cost,
                         total_expenses=total_expenses,
                         total_salaries=total_salaries,
                         net_profit=net_profit,
                         pending_payments=pending_payments,
                         orders_count=len(orders),
                         active_workers=active_workers,
                         month_revenue=month_revenue,
                         month_expenses=month_expenses,
                         month_salaries=month_salaries,
                         month_net=month_net,
                         monthly_breakdown=monthly_breakdown,
                         top_products=top_products,
                         supplier_debt_outstanding=supplier_debt_outstanding,
                         supplier_debt_count=supplier_debt_count,
                         total_stock_units=total_stock_units,
                         stock_products_count=len(stock_by_product),
                         high_stock_products=high_stock_products,
                         low_stock_products=low_stock_products,
                         money_in_brand=money_in_brand,
                         money_out_brand=money_out_brand)

@app.route('/api/sales-chart/<brand>')
@login_required
@admin_required
def sales_chart_data(brand):
    """API endpoint for sales chart data"""
    if brand not in ['URBRAND', 'SURVACCI', 'AZIZ']:
        return jsonify({'error': 'Invalid brand'}), 400
    
    # Get sales data for the last 12 months
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=365)
    
    orders = Order.query.filter(
        Order.brand == brand,
        Order.date >= start_date,
        Order.date <= end_date
    ).all()
    
    # Group by month
    monthly_sales = {}
    for order in orders:
        month_key = order.date.strftime('%Y-%m')
        if month_key not in monthly_sales:
            monthly_sales[month_key] = 0
        monthly_sales[month_key] += order.revenue
    
    # Fill in missing months with 0
    current_date = start_date.replace(day=1)
    labels = []
    data = []
    
    while current_date <= end_date:
        month_key = current_date.strftime('%Y-%m')
        labels.append(current_date.strftime('%b %Y'))
        data.append(monthly_sales.get(month_key, 0))
        
        # Move to next month
        if current_date.month == 12:
            current_date = current_date.replace(year=current_date.year + 1, month=1)
        else:
            current_date = current_date.replace(month=current_date.month + 1)
    
    return jsonify({
        'labels': labels,
        'data': data
    })

@app.route('/orders')
@login_required
def orders():
    page = request.args.get('page', 1, type=int)
    brand_filter = request.args.get('brand', '')
    client_id = request.args.get('client_id', type=int)

    query = Order.query
    if brand_filter:
        query = query.filter_by(brand=brand_filter)
    if client_id:
        query = query.filter_by(client_id=client_id)

    # Auto-sort by date (newest first)
    orders = query.order_by(Order.date.desc()).paginate(
        page=page, per_page=20, error_out=False
    )

    # ===== Restock alert: scan undelivered orders for stock shortages =====
    aggregate_shortage = {}
    undelivered = Order.query.filter(Order.delivered == False).all()
    for o in undelivered:
        storage_type_for_order = 'AZIZ' if o.brand == 'AZIZ' else 'SHARED'
        for it in o.order_items:
            if it.is_custom_product or not it.product_type: continue
            try:
                breakdown = json.loads(it.color_size_breakdown) if it.color_size_breakdown else {}
            except (ValueError, TypeError):
                breakdown = {}
            if not isinstance(breakdown, dict): continue
            for color, sizes in breakdown.items():
                if not isinstance(sizes, dict): continue
                for size, qty_needed in sizes.items():
                    try: qty_needed = int(qty_needed)
                    except (TypeError, ValueError): qty_needed = 0
                    if qty_needed <= 0: continue
                    inv = ColorSizeInventory.query.filter_by(
                        product_type_id=it.product_type_id,
                        storage_type=storage_type_for_order,
                        color=color, size=size
                    ).first()
                    in_stock = inv.quantity if inv else 0
                    short = max(0, qty_needed - in_stock)
                    if short > 0:
                        key = (it.product_type.name, color, size)
                        if key not in aggregate_shortage:
                            aggregate_shortage[key] = {
                                'product_name': it.product_type.name,
                                'color': color, 'size': size,
                                'short': 0, 'orders_affected': set()
                            }
                        aggregate_shortage[key]['short'] += short
                        aggregate_shortage[key]['orders_affected'].add(o.id)

    restock_list = sorted(
        ({'product_name': v['product_name'], 'color': v['color'], 'size': v['size'],
          'short': v['short'], 'orders_affected': len(v['orders_affected'])}
         for v in aggregate_shortage.values()),
        key=lambda x: -x['short']
    )
    restock_total = sum(r['short'] for r in restock_list)

    return render_template('orders.html', orders=orders, brand_filter=brand_filter,
                           restock_list=restock_list, restock_total=restock_total)

@app.route('/orders/new', methods=['GET', 'POST'])
@login_required  
def new_order():
    # Redirect to enhanced order form
    return redirect(url_for('enhanced_order'))


@app.route('/orders/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_order(id):
    order = Order.query.get_or_404(id)
    form = OrderForm(obj=order)
    
    if form.validate_on_submit():
        form.populate_obj(order)
        db.session.commit()
        flash('Order updated successfully!', 'success')
        return redirect(url_for('orders'))
    
    return render_template('order_form.html', form=form, title='Edit Order', order=order)

@app.route('/orders/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_order(id):
    order = Order.query.get_or_404(id)
    db.session.delete(order)
    db.session.commit()
    flash('Order deleted successfully!', 'success')
    return redirect(url_for('orders'))

@app.route('/orders/<int:id>/invoice')
@login_required
@admin_required
def generate_invoice(id):
    order = Order.query.get_or_404(id)
    pdf_data = generate_invoice_pdf(order)

    response = make_response(pdf_data)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename=invoice_{order.id}.pdf'

    return response


# ============================================================
# FACTORY COST CALCULATOR
# ============================================================

@app.route('/factory-calculator', methods=['GET', 'POST'])
@login_required
def factory_calculator():
    """Step 2: send batch to factory (pending), then receive it (completed)."""
    if request.method == 'POST':
        if not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('factory_calculator'))

        # Step 1: batch name + brand
        batch_name = (request.form.get('label') or '').strip()
        if not batch_name:
            flash('Please enter a batch name.', 'warning')
            return redirect(url_for('factory_calculator'))

        brand = request.form.get('brand') or None
        if brand and brand not in ('URBRAND', 'SURVACCI', 'AZIZ'):
            brand = None

        # Step 2: parse the fabric roll lines (product / colour / rolls / weight / expected)
        roll_products = request.form.getlist('roll_product[]')
        roll_products_new = request.form.getlist('roll_product_new[]')
        roll_colors = request.form.getlist('roll_color[]')
        roll_qtys = request.form.getlist('roll_qty[]')
        roll_kg = request.form.getlist('roll_kg[]')
        roll_grams = request.form.getlist('roll_grams[]')
        roll_expected = request.form.getlist('roll_expected[]')

        def _int(lst, idx):
            try:
                return int(lst[idx] or 0) if idx < len(lst) else 0
            except (TypeError, ValueError):
                return 0

        lines = []
        for i in range(len(roll_colors)):
            sel = (roll_products[i] if i < len(roll_products) else '').strip()
            if sel == '__new__':
                product = (roll_products_new[i] if i < len(roll_products_new) else '').strip()
            else:
                product = sel
            color = (roll_colors[i] if i < len(roll_colors) else '').strip()
            qty = _int(roll_qtys, i)
            kg = _int(roll_kg, i)
            grams = _int(roll_grams, i)
            expected = _int(roll_expected, i)
            # skip a fully blank row
            if not product and not color and qty == 0 and kg == 0 and grams == 0 and expected == 0:
                continue
            if not product or not color:
                flash('Each fabric roll needs a product name and a colour.', 'warning')
                return redirect(url_for('factory_calculator'))
            lines.append({
                'product': product,
                'color': color,
                'qty': qty,
                'weight': round(kg + grams / 1000.0, 3),
                'expected': expected,
            })

        if not lines:
            flash('Add at least one fabric roll before sending the batch.', 'warning')
            return redirect(url_for('factory_calculator'))

        total_expected = sum(l['expected'] for l in lines)
        total_weight = round(sum(l['weight'] for l in lines), 3)
        if total_expected <= 0:
            flash('Total expected pieces must be greater than zero.', 'warning')
            return redirect(url_for('factory_calculator'))

        calc = FactoryCalculation(
            label=batch_name,
            brand=brand,
            yield_rule_id=None,
            pieces_per_kilo_used=None,
            kilograms_sent=total_weight,
            expected_pieces=total_expected,
            actual_pieces=None,
            total_cost=None,
            status='pending',
            notes=(request.form.get('notes') or '').strip() or None,
            created_by=current_user.id
        )
        try:
            db.session.add(calc)
            db.session.flush()
            for l in lines:
                match = ProductType.query.filter(func.lower(ProductType.name) == l['product'].lower()).first()
                db.session.add(FactoryFabricRoll(
                    calc_id=calc.id,
                    product_type_id=match.id if match else None,
                    product_name=l['product'],
                    color=l['color'],
                    quantity=l['qty'],
                    weight_kg=l['weight'],
                    expected_pieces=l['expected'],
                ))
            db.session.commit()
            flash(f'Batch "{batch_name}" recorded — {total_expected} pieces expected from factory.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('factory_calculator'))

    pending = FactoryCalculation.query.filter(FactoryCalculation.status.in_(['pending', 'partial'])).order_by(FactoryCalculation.created_at.desc()).all()
    completed = FactoryCalculation.query.filter_by(status='received').order_by(FactoryCalculation.received_at.desc()).limit(50).all()
    yield_rules = FactoryYieldRule.query.order_by(FactoryYieldRule.name).all()

    # Typed-product autocomplete: existing product names + names used on past rolls
    suggestions = {p.name for p in ProductType.query.all() if p.name}
    suggestions |= {fr.product_name for fr in FactoryFabricRoll.query.all() if fr.product_name}
    product_suggestions = sorted(suggestions)

    return render_template('factory_calculator.html',
                           pending=pending, completed=completed,
                           yield_rules=yield_rules, product_suggestions=product_suggestions)


def _recompute_batch_totals(calc):
    """Recompute calc.actual_pieces / total_cost / status from its receipts."""
    receipts = list(calc.receipts or [])
    total_pieces = sum(r.pieces for r in receipts)
    total_cost = sum(r.cost for r in receipts)
    calc.actual_pieces = total_pieces if receipts else None
    calc.total_cost = total_cost if receipts else None
    if not receipts:
        calc.status = 'pending'
        calc.received_at = None
    elif total_pieces >= (calc.expected_pieces or 0):
        calc.status = 'received'
        calc.received_at = max((r.received_at for r in receipts), default=datetime.utcnow())
    else:
        calc.status = 'partial'
        calc.received_at = None


@app.route('/factory-calculator/<int:calc_id>/receive', methods=['POST'])
@login_required
@can_add_required
def receive_factory_batch(calc_id):
    """Log a partial or full receipt against a batch + auto-update storage inventory."""
    calc = FactoryCalculation.query.get_or_404(calc_id)
    if calc.status == 'received':
        flash('This batch is already complete. Reopen it first if you need to change anything.', 'warning')
        return redirect(url_for('factory_calculator'))
    try:
        cost = float(request.form.get('total_cost') or 0)
    except (TypeError, ValueError):
        flash('Please enter valid cost.', 'danger')
        return redirect(url_for('factory_calculator'))
    if cost < 0:
        flash('Cost must be positive.', 'warning')
        return redirect(url_for('factory_calculator'))
    notes = (request.form.get('notes') or '').strip() or None

    # Parse the received quantities. The form posts one colour×size matrix per
    # product in the batch, named cell_qty[<product_id>][<color>][<size>]. We
    # also still accept the older 2-part name cell_qty[<color>][<size>] and route
    # it to the batch's single catalog product when there is exactly one.
    import re as _re
    cell_re3 = _re.compile(r'^cell_qty\[([^\]]+)\]\[([^\]]+)\]\[([^\]]+)\]$')
    cell_re2 = _re.compile(r'^cell_qty\[([^\]]+)\]\[([^\]]+)\]$')

    # The catalog products actually sent with this batch (from the fabric rolls).
    catalog_pids = []
    for fr in calc.fabric_rolls:
        if fr.product_type_id and fr.product_type_id not in catalog_pids:
            catalog_pids.append(fr.product_type_id)

    breakdown = {}            # combined {color: {size: qty}} kept for the receipt record
    per_product = {}          # {product_id: {color: {size: qty}}} → drives storage
    pieces_total = 0
    for k, v in request.form.items():
        m3 = cell_re3.match(k)
        m2 = cell_re2.match(k) if not m3 else None
        if m3:
            try:
                pid = int(m3.group(1))
            except (TypeError, ValueError):
                pid = None
            color, size = m3.group(2), m3.group(3)
        elif m2:
            color, size = m2.group(1), m2.group(2)
            pid = catalog_pids[0] if len(catalog_pids) == 1 else None
        else:
            continue
        try:
            q = int(v)
        except (TypeError, ValueError):
            q = 0
        if q <= 0:
            continue
        pieces_total += q
        breakdown.setdefault(color, {})
        breakdown[color][size] = breakdown[color].get(size, 0) + q
        if pid:
            per_product.setdefault(pid, {}).setdefault(color, {})
            per_product[pid][color][size] = per_product[pid][color].get(size, 0) + q

    # Fallback for products without color/size — accept actual_pieces flat number
    if pieces_total == 0:
        try:
            pieces_total = int(request.form.get('actual_pieces') or 0)
        except (TypeError, ValueError):
            pieces_total = 0

    if pieces_total <= 0:
        flash('Enter at least one piece received.', 'warning')
        return redirect(url_for('factory_calculator'))

    # Determine storage type from batch's brand
    storage_type = 'AZIZ' if calc.brand == 'AZIZ' else 'SHARED'

    receipt = FactoryReceipt(
        calculation_id=calc.id,
        pieces=pieces_total,
        cost=cost,
        breakdown_json=json.dumps(breakdown) if breakdown else None,
        storage_type_used=storage_type,
        notes=notes,
        created_by=current_user.id
    )
    db.session.add(receipt)
    db.session.flush()

    # Auto-update storage inventory: each color/size cell goes to the product it
    # was logged under (the product selected on the batch's fabric roll).
    for pid, colors in per_product.items():
        for color, sizes in colors.items():
            for size, qty in sizes.items():
                if qty <= 0: continue
                ColorSizeInventory.update_inventory(pid, storage_type, color, size, qty)

    _recompute_batch_totals(calc)

    try:
        db.session.commit()
        if calc.status == 'received':
            msg = f'Final receipt logged. Batch complete: {calc.actual_pieces}/{calc.expected_pieces} pieces.'
            cat = 'success' if calc.actual_pieces >= calc.expected_pieces else 'warning'
        else:
            remaining = calc.expected_pieces - calc.actual_pieces
            msg = f'Partial receipt logged: {pieces_total} pieces. Total so far {calc.actual_pieces}/{calc.expected_pieces}, still waiting for {remaining}.'
            cat = 'info'
        flash(msg, cat)
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/<int:calc_id>/close', methods=['POST'])
@login_required
@can_add_required
def close_factory_batch(calc_id):
    """Mark a partial batch as final (factory not delivering more)."""
    calc = FactoryCalculation.query.get_or_404(calc_id)
    if calc.status == 'received':
        flash('Batch already complete.', 'info')
        return redirect(url_for('factory_calculator'))
    if calc.status == 'pending' or not calc.receipts:
        flash('Cannot close a batch with no receipts. Log at least one receipt first.', 'warning')
        return redirect(url_for('factory_calculator'))
    calc.status = 'received'
    calc.received_at = datetime.utcnow()
    try:
        db.session.commit()
        flash(f'Batch closed as final at {calc.actual_pieces}/{calc.expected_pieces} pieces.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/<int:calc_id>/defect', methods=['POST'])
@login_required
@can_add_required
def log_factory_defect(calc_id):
    """Log defective pieces against a batch (factory error / fabric defect / other)."""
    calc = FactoryCalculation.query.get_or_404(calc_id)
    try:
        pieces = int(request.form.get('pieces') or 0)
    except (TypeError, ValueError):
        pieces = 0
    reason = (request.form.get('reason') or '').strip().lower()
    notes = (request.form.get('notes') or '').strip() or None

    if pieces <= 0:
        flash('Pieces must be greater than zero.', 'warning')
        return redirect(url_for('factory_calculator'))
    if reason not in ('factory', 'fabric', 'other'):
        flash('Pick a defect reason.', 'warning')
        return redirect(url_for('factory_calculator'))

    # Cap at received pieces (can't have more defects than received)
    received = calc.actual_pieces or 0
    already_defective = calc.defective_pieces
    max_more = max(0, received - already_defective)
    if pieces > max_more:
        flash(f'Only {max_more} pieces can still be marked defective '
              f'({received} received, {already_defective} already flagged).', 'warning')
        return redirect(url_for('factory_calculator'))

    defect = FactoryDefect(
        calculation_id=calc.id,
        pieces=pieces,
        reason=reason,
        notes=notes,
        recorded_by=current_user.id
    )
    db.session.add(defect)
    try:
        db.session.commit()
        flash(f'{pieces} defective piece(s) recorded ({reason}).', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/defect/<int:defect_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_factory_defect(defect_id):
    """Delete a defect record — admin only."""
    defect = FactoryDefect.query.get_or_404(defect_id)
    try:
        db.session.delete(defect)
        db.session.commit()
        flash('Defect record removed.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/receipt/<int:receipt_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_factory_receipt(receipt_id):
    """Delete a single receipt entry — admin only. Recomputes parent batch."""
    receipt = FactoryReceipt.query.get_or_404(receipt_id)
    calc = receipt.calculation
    try:
        db.session.delete(receipt)
        db.session.flush()
        _recompute_batch_totals(calc)
        db.session.commit()
        flash('Receipt deleted. Batch totals recomputed.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/<int:calc_id>/reopen', methods=['POST'])
@login_required
@admin_required
def reopen_factory_batch(calc_id):
    """Send a received batch back to pending (admin only — wipes all receipts)."""
    calc = FactoryCalculation.query.get_or_404(calc_id)
    for r in list(calc.receipts or []):
        db.session.delete(r)
    calc.status = 'pending'
    calc.actual_pieces = None
    calc.total_cost = None
    calc.received_at = None
    try:
        db.session.commit()
        flash('Batch reopened — all receipts cleared, back to pending.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


@app.route('/factory-calculator/<int:calc_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_factory_calculation(calc_id):
    calc = FactoryCalculation.query.get_or_404(calc_id)
    try:
        db.session.delete(calc)
        db.session.commit()
        flash('Calculation deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_calculator'))


# ===== Step 1 — yield rules =====

@app.route('/factory-yields', methods=['GET', 'POST'])
@login_required
def factory_yields():
    """Step 1: define how many pieces each product type yields per kilo of fabric."""
    if request.method == 'POST':
        if not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('factory_yields'))
        # Pick product from catalog (preferred) OR fall back to free-text name
        product_id = request.form.get('product_type_id')
        product = ProductType.query.get(int(product_id)) if (product_id and product_id.isdigit()) else None
        name = (product.name if product else (request.form.get('name') or '').strip())
        try:
            ppk = float(request.form.get('pieces_per_kilo') or 0)
        except (TypeError, ValueError):
            ppk = 0
        notes = (request.form.get('notes') or '').strip() or None

        if not name or ppk <= 0:
            flash('Pick a product (or enter a name) and a pieces-per-kilo greater than 0.', 'warning')
            return redirect(url_for('factory_yields'))

        if FactoryYieldRule.query.filter_by(name=name).first():
            flash(f'A yield rule for "{name}" already exists. Edit it instead.', 'warning')
            return redirect(url_for('factory_yields'))

        rule = FactoryYieldRule(name=name, product_type_id=(product.id if product else None),
                                pieces_per_kilo=ppk, notes=notes, created_by=current_user.id)
        try:
            db.session.add(rule)
            db.session.commit()
            flash(f'Yield rule for "{name}" added.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('factory_yields'))

    rules = FactoryYieldRule.query.order_by(FactoryYieldRule.name).all()
    products = ProductType.query.order_by(ProductType.name).all()
    return render_template('factory_yields.html', rules=rules, products=products)


@app.route('/factory-yields/<int:rule_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_factory_yield(rule_id):
    rule = FactoryYieldRule.query.get_or_404(rule_id)
    name = (request.form.get('name') or '').strip()
    try:
        ppk = float(request.form.get('pieces_per_kilo') or 0)
    except (TypeError, ValueError):
        ppk = 0
    notes = (request.form.get('notes') or '').strip() or None

    if not name or ppk <= 0:
        flash('Provide a product name and a pieces-per-kilo greater than 0.', 'warning')
        return redirect(url_for('factory_yields'))

    rule.name = name
    rule.pieces_per_kilo = ppk
    rule.notes = notes
    try:
        db.session.commit()
        flash('Yield rule updated.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_yields'))


@app.route('/factory-yields/<int:rule_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_factory_yield(rule_id):
    rule = FactoryYieldRule.query.get_or_404(rule_id)
    try:
        db.session.delete(rule)
        db.session.commit()
        flash('Yield rule deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('factory_yields'))


# ============================================================
# ASSETS / NET PROFIT (الأصول)
# ============================================================

@app.route('/assets')
@login_required
@admin_required
def assets():
    """Detailed net-worth view: inventory value, receivables, payables, real net profit."""
    # --- Cash flow (lifetime) ---
    all_orders = Order.query.all()
    total_revenue_in = sum(o.paid_amount or 0 for o in all_orders)               # actual money received
    total_transfers_in = sum(t.amount or 0 for t in MoneyTransfer.query.all())   # company money transfers in
    total_revenue_potential = sum(o.net_amount for o in all_orders)              # if everyone paid up
    total_expenses_cash = sum(e.amount for e in Expense.query.all())             # all cash outflows
    total_supplier_outstanding = sum(d.outstanding for d in SupplierDebt.query.all())
    total_customer_outstanding = sum(o.remaining_amount or 0 for o in all_orders)
    total_advances_outstanding = sum(a.amount for a in WorkerAdvance.query.filter_by(settled=False).all())

    # --- Inventory value: for each product, sum quantity × cost_price across storage types ---
    inventory_rows = ColorSizeInventory.query.all()
    product_inventory = {}
    for inv in inventory_rows:
        if inv.quantity <= 0: continue
        prod = inv.product_type
        if not prod: continue
        key = prod.id
        if key not in product_inventory:
            product_inventory[key] = {
                'product': prod,
                'units': 0,
                'cost_price': prod.cost_price or 0,
                'selling_price': prod.selling_price or 0,
                'cost_value': 0,
                'retail_value': 0,
                'cells': []
            }
        product_inventory[key]['units'] += inv.quantity
        product_inventory[key]['cost_value'] += inv.quantity * (prod.cost_price or 0)
        product_inventory[key]['retail_value'] += inv.quantity * (prod.selling_price or 0)
        product_inventory[key]['cells'].append({
            'color': inv.color, 'size': inv.size, 'quantity': inv.quantity,
            'storage': inv.storage_type
        })
    inventory_list = sorted(product_inventory.values(), key=lambda x: -x['retail_value'])

    total_inventory_cost = sum(p['cost_value'] for p in inventory_list)
    total_inventory_retail = sum(p['retail_value'] for p in inventory_list)
    total_inventory_units = sum(p['units'] for p in inventory_list)

    # --- Per-product sales summary: how many sold vs in stock ---
    sales_by_product = {}
    for o in all_orders:
        for it in o.order_items:
            if it.is_custom_product or not it.product_type: continue
            pid = it.product_type_id
            if pid not in sales_by_product:
                sales_by_product[pid] = {
                    'product': it.product_type, 'qty_sold': 0, 'revenue': 0, 'cost': 0
                }
            net_q = it.net_quantity  # after returns
            sales_by_product[pid]['qty_sold'] += net_q
            sales_by_product[pid]['revenue'] += net_q * (it.unit_price or 0)
            sales_by_product[pid]['cost'] += net_q * (it.product_type.cost_price or 0)

    # Merge with inventory so each product shows: sold + in stock + profit so far + potential
    product_breakdown = []
    all_product_ids = set(product_inventory.keys()) | set(sales_by_product.keys())
    for pid in all_product_ids:
        prod = (product_inventory.get(pid) or {}).get('product') or sales_by_product.get(pid, {}).get('product')
        if not prod: continue
        inv_info = product_inventory.get(pid, {'units': 0, 'cost_value': 0, 'retail_value': 0})
        sales_info = sales_by_product.get(pid, {'qty_sold': 0, 'revenue': 0, 'cost': 0})
        gross_profit_realised = sales_info['revenue'] - sales_info['cost']
        gross_profit_potential = inv_info['retail_value'] - inv_info['cost_value']
        product_breakdown.append({
            'product': prod,
            'units_sold': sales_info['qty_sold'],
            'revenue_realised': sales_info['revenue'],
            'cost_of_sold': sales_info['cost'],
            'profit_realised': gross_profit_realised,
            'units_in_stock': inv_info['units'],
            'stock_cost': inv_info['cost_value'],
            'stock_retail': inv_info['retail_value'],
            'profit_potential': gross_profit_potential,
        })
    product_breakdown.sort(key=lambda x: -(x['profit_realised'] + x['profit_potential']))

    # --- Net worth math ---
    cash_position = total_revenue_in + total_transfers_in - total_expenses_cash
    realised_profit = sum(p['profit_realised'] for p in product_breakdown)
    potential_profit = sum(p['profit_potential'] for p in product_breakdown)

    net_worth = (
        cash_position
        + total_inventory_cost           # value of stock you own (at cost)
        + total_customer_outstanding     # money customers still owe you
        - total_supplier_outstanding     # money you owe suppliers
        - total_advances_outstanding     # money workers took as advance, not yet deducted
    )

    return render_template('assets.html',
                           cash_position=cash_position,
                           total_revenue_in=total_revenue_in,
                           total_transfers_in=total_transfers_in,
                           total_revenue_potential=total_revenue_potential,
                           total_expenses_cash=total_expenses_cash,
                           total_inventory_cost=total_inventory_cost,
                           total_inventory_retail=total_inventory_retail,
                           total_inventory_units=total_inventory_units,
                           total_customer_outstanding=total_customer_outstanding,
                           total_supplier_outstanding=total_supplier_outstanding,
                           total_advances_outstanding=total_advances_outstanding,
                           realised_profit=realised_profit,
                           potential_profit=potential_profit,
                           net_worth=net_worth,
                           product_breakdown=product_breakdown,
                           inventory_list=inventory_list)


# ============================================================
# SUPPLIER DEBTS — fabric/material taken on credit
# ============================================================

@app.route('/supplier-debts', methods=['GET', 'POST'])
@login_required
@admin_required
def supplier_debts():
    if request.method == 'POST':
        if not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('supplier_debts'))

        # Distributor: pick from dropdown OR create on the fly
        distributor_id = request.form.get('distributor_id')
        new_distributor_name = (request.form.get('new_distributor_name') or '').strip()
        distributor = None
        if distributor_id and distributor_id.isdigit():
            distributor = Distributor.query.get(int(distributor_id))
        elif new_distributor_name:
            existing = Distributor.query.filter_by(name=new_distributor_name).first()
            if existing:
                distributor = existing
            else:
                distributor = Distributor(
                    name=new_distributor_name,
                    location=(request.form.get('new_distributor_location') or '').strip() or None,
                    phone=(request.form.get('new_distributor_phone') or '').strip() or None,
                    created_by=current_user.id
                )
                db.session.add(distributor)
                db.session.flush()

        if not distributor:
            flash('Pick a distributor or enter a new one.', 'warning')
            return redirect(url_for('supplier_debts'))

        desc = (request.form.get('description') or '').strip() or None
        try:
            total = float(request.form.get('total_amount') or 0)
        except (TypeError, ValueError):
            total = 0
        date_str = request.form.get('date_taken')
        try:
            date_taken = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.utcnow().date()
        except ValueError:
            date_taken = datetime.utcnow().date()
        brand = request.form.get('brand') or None
        if brand and brand not in ('URBRAND', 'SURVACCI', 'AZIZ', 'SHARED'):
            brand = None
        notes = (request.form.get('notes') or '').strip() or None

        if total <= 0:
            flash('A positive total amount is required.', 'warning')
            return redirect(url_for('supplier_debts'))

        debt = SupplierDebt(
            distributor_id=distributor.id,
            supplier_name=distributor.name,    # kept synced for backward compat
            description=desc, total_amount=total,
            brand=brand, date_taken=date_taken, notes=notes,
            created_by=current_user.id
        )
        try:
            db.session.add(debt)
            db.session.commit()
            flash(f'Debt of EGP {total:,.0f} to "{distributor.name}" recorded.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('supplier_debts'))

    status = request.args.get('status', 'all')
    q = (request.args.get('q') or '').strip()
    distributor_filter = request.args.get('distributor', '')

    query = SupplierDebt.query
    if q:
        like = f'%{q}%'
        query = query.filter(
            (SupplierDebt.supplier_name.ilike(like)) |
            (SupplierDebt.description.ilike(like))
        )
    if distributor_filter and distributor_filter.isdigit():
        query = query.filter(SupplierDebt.distributor_id == int(distributor_filter))
    debts = query.order_by(SupplierDebt.date_taken.desc()).all()
    if status in ('outstanding', 'partial', 'paid'):
        debts = [d for d in debts if d.status == status]

    total_outstanding = sum(d.outstanding for d in debts)
    total_owed_amount = sum(d.total_amount for d in debts)
    total_paid_amount = sum(d.total_paid for d in debts)

    distributors = Distributor.query.order_by(Distributor.name).all()
    selected_distributor = Distributor.query.get(int(distributor_filter)) if (distributor_filter and distributor_filter.isdigit()) else None

    return render_template('supplier_debts.html',
                           debts=debts,
                           status=status, q=q,
                           distributors=distributors,
                           selected_distributor=selected_distributor,
                           distributor_filter=distributor_filter,
                           total_outstanding=total_outstanding,
                           total_owed_amount=total_owed_amount,
                           total_paid_amount=total_paid_amount,
                           debts_count=len(debts))


@app.route('/distributors', methods=['GET', 'POST'])
@login_required
@admin_required
def distributors():
    """Directory of all suppliers/distributors with their totals."""
    if request.method == 'POST':
        if not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('distributors'))
        name = (request.form.get('name') or '').strip()
        if not name:
            flash('Name is required.', 'warning')
            return redirect(url_for('distributors'))
        if Distributor.query.filter_by(name=name).first():
            flash(f'Distributor "{name}" already exists.', 'warning')
            return redirect(url_for('distributors'))
        dist = Distributor(
            name=name,
            location=(request.form.get('location') or '').strip() or None,
            phone=(request.form.get('phone') or '').strip() or None,
            notes=(request.form.get('notes') or '').strip() or None,
            created_by=current_user.id
        )
        try:
            db.session.add(dist)
            db.session.commit()
            flash(f'Distributor "{name}" added.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('distributors'))

    q = (request.args.get('q') or '').strip()
    query = Distributor.query
    if q:
        like = f'%{q}%'
        query = query.filter(
            (Distributor.name.ilike(like)) |
            (Distributor.location.ilike(like)) |
            (Distributor.phone.ilike(like))
        )
    distributors = query.order_by(Distributor.name).all()
    return render_template('distributors.html', distributors=distributors, q=q)


@app.route('/distributors/<int:dist_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_distributor(dist_id):
    dist = Distributor.query.get_or_404(dist_id)
    name = (request.form.get('name') or '').strip()
    if not name:
        flash('Name cannot be empty.', 'warning')
        return redirect(url_for('distributors'))
    # Check name conflict
    other = Distributor.query.filter(Distributor.name == name, Distributor.id != dist_id).first()
    if other:
        flash(f'Another distributor already uses the name "{name}".', 'warning')
        return redirect(url_for('distributors'))

    old_name = dist.name
    dist.name = name
    dist.location = (request.form.get('location') or '').strip() or None
    dist.phone = (request.form.get('phone') or '').strip() or None
    dist.notes = (request.form.get('notes') or '').strip() or None

    # Keep supplier_name on existing debts in sync
    for d in dist.debts:
        d.supplier_name = name

    try:
        db.session.commit()
        flash(f'Distributor "{old_name}" → "{name}" updated.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('distributors'))


@app.route('/distributors/<int:dist_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_distributor(dist_id):
    dist = Distributor.query.get_or_404(dist_id)
    if dist.debts:
        flash(f'Cannot delete "{dist.name}" — they have {len(dist.debts)} debt record(s). Delete those first.', 'warning')
        return redirect(url_for('distributors'))
    name = dist.name
    try:
        db.session.delete(dist)
        db.session.commit()
        flash(f'Distributor "{name}" deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('distributors'))


@app.route('/supplier-debts/<int:debt_id>/pay', methods=['POST'])
@login_required
@can_add_required
def pay_supplier_debt(debt_id):
    debt = SupplierDebt.query.get_or_404(debt_id)
    try:
        amount = float(request.form.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        flash('Enter a positive payment amount.', 'warning')
        return redirect(url_for('supplier_debts'))

    date_str = request.form.get('date_paid')
    try:
        date_paid = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.utcnow().date()
    except ValueError:
        date_paid = datetime.utcnow().date()
    method = (request.form.get('method') or '').strip() or None
    notes = (request.form.get('notes') or '').strip() or None

    # Cap at outstanding so we don't overpay
    outstanding = debt.outstanding
    if amount > outstanding:
        flash(f'Payment capped at outstanding balance EGP {outstanding:,.0f}.', 'info')
        amount = outstanding

    if amount <= 0:
        flash('This debt is already fully paid.', 'info')
        return redirect(url_for('supplier_debts'))

    # Create the matching expense entry (cash actually leaves your business now)
    expense_brand = debt.brand if debt.brand in ('URBRAND', 'SURVACCI', 'AZIZ') else 'URBRAND'
    expense_name = f'Supplier payment — {debt.supplier_name}'
    if debt.description:
        expense_name += f' ({debt.description[:60]})'
    expense = Expense(
        name=expense_name,
        amount=amount,
        date=date_paid,
        brand=expense_brand,
        notes=f'Auto-created from supplier debt #{debt.id}. Method: {method or "—"}. {notes or ""}',
        created_by=current_user.id
    )
    db.session.add(expense)
    db.session.flush()

    payment = SupplierPayment(
        debt_id=debt.id,
        amount=amount,
        date_paid=date_paid,
        method=method,
        notes=notes,
        expense_id=expense.id,
        created_by=current_user.id
    )
    db.session.add(payment)

    try:
        db.session.commit()
        # Refresh status
        new_outstanding = debt.outstanding
        if new_outstanding <= 0.01:
            flash(f'Payment of EGP {amount:,.0f} recorded. Debt is now fully paid.', 'success')
        else:
            flash(f'Payment of EGP {amount:,.0f} recorded. Remaining: EGP {new_outstanding:,.0f}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('supplier_debts'))


@app.route('/supplier-debts/<int:debt_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_supplier_debt(debt_id):
    debt = SupplierDebt.query.get_or_404(debt_id)
    name = debt.supplier_name
    # Delete linked expenses too
    for p in list(debt.payments):
        if p.expense_id:
            exp = Expense.query.get(p.expense_id)
            if exp: db.session.delete(exp)
    try:
        db.session.delete(debt)
        db.session.commit()
        flash(f'Debt to "{name}" and all its payments deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('supplier_debts'))


@app.route('/supplier-debts/payment/<int:payment_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_supplier_payment(payment_id):
    p = SupplierPayment.query.get_or_404(payment_id)
    # Delete the auto-created expense too
    if p.expense_id:
        exp = Expense.query.get(p.expense_id)
        if exp: db.session.delete(exp)
    try:
        db.session.delete(p)
        db.session.commit()
        flash('Payment deleted (and its expense entry removed).', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('supplier_debts'))


# ============================================================
# ATTENDANCE — selfie + GPS clock-in / clock-out
# ============================================================

def _resolve_clock_worker():
    """Resolve which worker the current clock action applies to.

    Admins pick a worker from the form; non-admins are auto-resolved to the
    Worker record linked to their login. Returns (worker, my_worker).
    """
    my_worker = Worker.query.filter_by(linked_user_id=current_user.id, is_active=True).first()
    if current_user.is_admin():
        try:
            worker_id = int(request.form.get('worker_id') or 0)
        except (TypeError, ValueError):
            worker_id = 0
        worker = Worker.query.get(worker_id) if worker_id else None
    else:
        worker = my_worker
    return worker, my_worker


def _parse_geo():
    """Parse latitude / longitude / accuracy from the posted clock form."""
    def num(name):
        v = request.form.get(name)
        try:
            return float(v) if v not in (None, '') else None
        except (TypeError, ValueError):
            return None
    return num('latitude'), num('longitude'), num('accuracy')


def _today_records(my_worker):
    """Today's attendance rows — all workers for admins, own row otherwise."""
    today = datetime.utcnow().date()
    if current_user.is_admin():
        return WorkerAttendance.query.filter_by(date=today).all()
    if my_worker:
        return WorkerAttendance.query.filter_by(worker_id=my_worker.id, date=today).all()
    return []


@app.route('/attendance/clock-in', methods=['GET', 'POST'])
@login_required
def attendance_clock_in():
    """Worker clocks IN for today with a selfie + browser geolocation.

    - Admins can pick any active worker.
    - Non-admin users are auto-resolved to their linked Worker (no picker).
    """
    my_worker = Worker.query.filter_by(linked_user_id=current_user.id, is_active=True).first()

    if request.method == 'POST':
        worker, my_worker = _resolve_clock_worker()
        if not worker or not worker.is_active:
            flash('No worker linked to your account. Ask an admin to link your login to a worker.', 'warning')
            return redirect(url_for('attendance_clock_in'))

        photo = request.form.get('photo') or None
        if not photo:
            flash('Please capture a selfie before clocking in.', 'warning')
            return redirect(url_for('attendance_clock_in'))

        lat, lng, acc = _parse_geo()
        now = datetime.utcnow()
        today = now.date()

        att = WorkerAttendance.query.filter_by(worker_id=worker.id, date=today).first()
        if att and att.clock_in_at:
            flash(f'{worker.name} already clocked in today at {att.clock_in_at.strftime("%H:%M")}.', 'info')
            return redirect(url_for('attendance_clock_in', success=worker.id))

        if not att:
            att = WorkerAttendance(worker_id=worker.id, date=today, created_by=current_user.id)
            db.session.add(att)

        att.present = True
        att.photo = photo
        att.latitude = lat
        att.longitude = lng
        att.location_accuracy = acc
        att.clock_in_at = now
        att.check_in_time = now.time()

        try:
            db.session.commit()
            flash(f'Clock-in saved for {worker.name} at {now.strftime("%H:%M")}.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('attendance_clock_in', success=worker.id))

    success_worker_id = request.args.get('success', type=int)
    workers = Worker.query.filter_by(is_active=True).order_by(Worker.name).all() if current_user.is_admin() else []
    records = _today_records(my_worker)
    records.sort(key=lambda a: a.clock_in_at or a.created_at or datetime.min, reverse=True)

    return render_template('attendance_capture.html',
                           mode='in',
                           workers=workers,
                           records=records,
                           success_worker_id=success_worker_id,
                           my_worker=my_worker)


@app.route('/attendance/clock-out', methods=['GET', 'POST'])
@login_required
def attendance_clock_out():
    """Worker clocks OUT for today with a selfie + browser geolocation.

    Requires an existing clock-in for the same day — you cannot clock out
    before clocking in.
    """
    my_worker = Worker.query.filter_by(linked_user_id=current_user.id, is_active=True).first()

    if request.method == 'POST':
        worker, my_worker = _resolve_clock_worker()
        if not worker or not worker.is_active:
            flash('No worker linked to your account. Ask an admin to link your login to a worker.', 'warning')
            return redirect(url_for('attendance_clock_out'))

        photo = request.form.get('photo') or None
        if not photo:
            flash('Please capture a selfie before clocking out.', 'warning')
            return redirect(url_for('attendance_clock_out'))

        now = datetime.utcnow()
        today = now.date()
        att = WorkerAttendance.query.filter_by(worker_id=worker.id, date=today).first()

        if not att or not att.clock_in_at:
            flash(f'{worker.name} has not clocked in today — clock in first before clocking out.', 'warning')
            return redirect(url_for('attendance_clock_out'))
        if att.clock_out_at:
            flash(f'{worker.name} already clocked out today at {att.clock_out_at.strftime("%H:%M")}.', 'info')
            return redirect(url_for('attendance_clock_out', success=worker.id))

        lat, lng, acc = _parse_geo()
        att.photo_out = photo
        att.latitude_out = lat
        att.longitude_out = lng
        att.location_accuracy_out = acc
        att.clock_out_at = now
        att.check_out_time = now.time()

        try:
            db.session.commit()
            flash(f'Clock-out saved for {worker.name} at {now.strftime("%H:%M")}.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('attendance_clock_out', success=worker.id))

    success_worker_id = request.args.get('success', type=int)
    workers = Worker.query.filter_by(is_active=True).order_by(Worker.name).all() if current_user.is_admin() else []
    records = _today_records(my_worker)
    records.sort(key=lambda a: a.clock_out_at or a.clock_in_at or datetime.min, reverse=True)

    return render_template('attendance_capture.html',
                           mode='out',
                           workers=workers,
                           records=records,
                           success_worker_id=success_worker_id,
                           my_worker=my_worker)


# ============================================================
# WAITING LIST — paid but not yet delivered
# ============================================================

@app.route('/waiting-list')
@login_required
def waiting_list():
    """List all paid-but-undelivered orders, oldest first."""
    brand_filter = request.args.get('brand', 'ALL')
    q = (request.args.get('q') or '').strip()

    query = Order.query.filter(
        Order.delivered == False,
        Order.paid_amount > 0
    )
    if brand_filter in ('URBRAND', 'SURVACCI', 'AZIZ'):
        query = query.filter(Order.brand == brand_filter)
    if q:
        like = f'%{q}%'
        query = query.filter(
            (Order.order_code.ilike(like)) |
            (Order.client_name.ilike(like)) |
            (Order.phone_number.ilike(like))
        )
    # Oldest first — sorted by order date
    orders = query.order_by(Order.date.asc(), Order.created_at.asc()).all()

    today = datetime.utcnow().date()
    rows = []
    for o in orders:
        items_summary = []
        # Stock shortage analysis: per-cell list (color, size, ordered, in_stock, short)
        shortage_cells = []
        all_cells = []     # full breakdown including OK ones for the popup details
        storage_type_for_order = 'AZIZ' if o.brand == 'AZIZ' else 'SHARED'

        for it in o.order_items:
            if it.is_custom_product:
                name = it.custom_product_name or 'Custom'
            elif it.product_type:
                name = it.product_type.name
            else:
                name = 'Unknown'
            items_summary.append(f'{it.quantity}× {name}')

            # Skip stock analysis for custom products (not in catalog)
            if it.is_custom_product or not it.product_type:
                continue

            try:
                breakdown = json.loads(it.color_size_breakdown) if it.color_size_breakdown else {}
            except (ValueError, TypeError):
                breakdown = {}
            if not isinstance(breakdown, dict): continue

            for color, sizes in breakdown.items():
                if not isinstance(sizes, dict): continue
                for size, qty_needed in sizes.items():
                    try:
                        qty_needed = int(qty_needed)
                    except (TypeError, ValueError):
                        qty_needed = 0
                    if qty_needed <= 0: continue
                    inv = ColorSizeInventory.query.filter_by(
                        product_type_id=it.product_type_id,
                        storage_type=storage_type_for_order,
                        color=color, size=size
                    ).first()
                    in_stock = inv.quantity if inv else 0
                    short = max(0, qty_needed - in_stock)
                    cell = {
                        'product_name': name,
                        'color': color,
                        'size': size,
                        'needed': qty_needed,
                        'in_stock': in_stock,
                        'short': short,
                    }
                    all_cells.append(cell)
                    if short > 0:
                        shortage_cells.append(cell)

        days_waiting = (today - o.date).days if o.date else 0
        rows.append({
            'order': o,
            'items_text': ', '.join(items_summary) if items_summary else '—',
            'days_waiting': days_waiting,
            'urgency': 'overdue' if days_waiting >= 14 else ('warning' if days_waiting >= 7 else 'ok'),
            'all_cells': all_cells,
            'shortage_cells': shortage_cells,
            'has_shortage': len(shortage_cells) > 0,
        })

    total_paid = sum(r['order'].paid_amount for r in rows)
    total_pending_value = sum(r['order'].net_amount for r in rows)
    longest_wait = max((r['days_waiting'] for r in rows), default=0)
    short_orders_count = sum(1 for r in rows if r['has_shortage'])
    total_missing_pieces = sum(c['short'] for r in rows for c in r['shortage_cells'])

    # Aggregate shortage across all waiting orders → "you need to procure these to fulfil everyone"
    aggregate_shortage = {}
    for r in rows:
        for cell in r['shortage_cells']:
            key = (cell['product_name'], cell['color'], cell['size'])
            if key not in aggregate_shortage:
                aggregate_shortage[key] = {
                    'product_name': cell['product_name'],
                    'color': cell['color'],
                    'size': cell['size'],
                    'short': 0,
                    'orders_affected': 0,
                }
            aggregate_shortage[key]['short'] += cell['short']
            aggregate_shortage[key]['orders_affected'] += 1
    aggregate_shortage_list = sorted(aggregate_shortage.values(), key=lambda x: -x['short'])

    return render_template('waiting_list.html',
                           rows=rows,
                           brand_filter=brand_filter,
                           q=q,
                           total_count=len(rows),
                           total_paid=total_paid,
                           total_pending_value=total_pending_value,
                           longest_wait=longest_wait,
                           short_orders_count=short_orders_count,
                           total_missing_pieces=total_missing_pieces,
                           aggregate_shortage=aggregate_shortage_list)


@app.route('/orders/<int:id>/deliver', methods=['POST'])
@login_required
@can_add_required
def mark_delivered(id):
    """Legacy quick mark — kept for backward compatibility. Use /pickup for richer actions."""
    order = Order.query.get_or_404(id)
    order.delivered = True
    order.delivered_at = datetime.utcnow()
    if (order.delivered_pieces or 0) < (order.total_pieces or 0):
        order.delivered_pieces = order.total_pieces or 0
    try:
        db.session.commit()
        flash(f'Order {order.order_code} marked as delivered.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('waiting_list'))


@app.route('/orders/<int:id>/pickup', methods=['POST'])
@login_required
@can_add_required
def pickup_order(id):
    """Record a pickup event with optional partial pieces + payment + action.

    Form fields:
      - pieces: int (how many picked up this trip)
      - payment_received: float (extra money received this pickup)
      - action: 'partial' | 'full_paid' | 'full_deposit' | 'full_owes'
      - notes: text (optional)
    """
    order = Order.query.get_or_404(id)
    if order.delivered:
        flash('Order is already delivered. Use Undo Delivery first to make changes.', 'warning')
        return redirect(request.referrer or url_for('waiting_list'))

    try:
        pieces = int(request.form.get('pieces') or 0)
        payment = float(request.form.get('payment_received') or 0)
    except (TypeError, ValueError):
        flash('Invalid numbers.', 'danger')
        return redirect(request.referrer or url_for('waiting_list'))

    action = (request.form.get('action') or '').strip()
    notes = (request.form.get('notes') or '').strip() or None

    if pieces < 0 or payment < 0:
        flash('Numbers must be positive.', 'warning')
        return redirect(request.referrer or url_for('waiting_list'))

    # Cap pieces to remaining
    remaining_to_deliver = order.pieces_remaining_to_deliver
    if pieces > remaining_to_deliver:
        pieces = remaining_to_deliver

    if pieces == 0 and payment == 0:
        flash('Nothing to record — enter pieces or a payment.', 'warning')
        return redirect(request.referrer or url_for('waiting_list'))

    # Apply the pickup
    order.delivered_pieces = (order.delivered_pieces or 0) + pieces
    if payment > 0:
        order.paid_amount = (order.paid_amount or 0) + payment
        order.remaining_amount = max(0, (order.net_amount or 0) - order.paid_amount)

    # Apply the chosen action
    if action == 'full_paid':
        # Pay rest, mark fully delivered
        if order.remaining_amount > 0:
            order.paid_amount = (order.paid_amount or 0) + order.remaining_amount
            order.remaining_amount = 0
        order.delivered_pieces = order.total_pieces or order.delivered_pieces
        order.delivered = True
        order.delivered_at = datetime.utcnow()
    elif action == 'full_deposit':
        # Settle with deposit, no extra money received, mark delivered
        order.remaining_amount = 0
        order.delivered_pieces = order.total_pieces or order.delivered_pieces
        order.delivered = True
        order.delivered_at = datetime.utcnow()
    elif action == 'full_owes':
        # Mark delivered, money unchanged
        order.delivered_pieces = order.total_pieces or order.delivered_pieces
        order.delivered = True
        order.delivered_at = datetime.utcnow()
    elif action == 'partial':
        # Stays in waiting list — auto-mark delivered if all pieces are now picked up
        if order.total_pieces and order.delivered_pieces >= order.total_pieces:
            order.delivered = True
            order.delivered_at = datetime.utcnow()

    delivery = OrderDelivery(
        order_id=order.id,
        pieces=pieces,
        payment_received=payment,
        action=action or 'partial',
        notes=notes,
        created_by=current_user.id
    )
    db.session.add(delivery)

    try:
        db.session.commit()
        msg_bits = []
        if pieces > 0: msg_bits.append(f'{pieces} pcs picked up')
        if payment > 0: msg_bits.append(f'EGP {payment:,.0f} received')
        if order.delivered: msg_bits.append('order fully delivered')
        flash(' · '.join(msg_bits) or 'Pickup recorded.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('waiting_list'))


@app.route('/orders/<int:id>/cancel-refund', methods=['POST'])
@login_required
@admin_required
def cancel_order_refund(id):
    """Cancel an order and refund the deposit. Order is DELETED (admin only)."""
    order = Order.query.get_or_404(id)
    code = order.order_code
    try:
        db.session.delete(order)
        db.session.commit()
        flash(f'Order {code} cancelled and deposit returned. Order removed.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('waiting_list'))


@app.route('/orders/<int:id>/add-payment', methods=['POST'])
@login_required
@can_add_required
def add_payment(id):
    """Quick-add a payment without going through the full edit screen."""
    order = Order.query.get_or_404(id)
    try:
        amount = float(request.form.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        flash('Enter a positive amount.', 'warning')
        return redirect(request.referrer or url_for('orders'))

    notes = (request.form.get('notes') or '').strip() or None

    order.paid_amount = (order.paid_amount or 0) + amount
    order.remaining_amount = max(0, (order.net_amount or 0) - order.paid_amount)

    # Log it as a delivery-event with 0 pieces — just for audit trail
    db.session.add(OrderDelivery(
        order_id=order.id,
        pieces=0,
        payment_received=amount,
        action='payment',
        notes=notes,
        created_by=current_user.id
    ))

    try:
        db.session.commit()
        flash(f'Payment of EGP {amount:,.0f} added to order {order.order_code}. Remaining: EGP {order.remaining_amount:,.0f}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('orders'))


@app.route('/orders/<int:id>/undeliver', methods=['POST'])
@login_required
@admin_required
def undo_delivery(id):
    """Undo a delivery — Admin only."""
    order = Order.query.get_or_404(id)
    order.delivered = False
    order.delivered_at = None
    try:
        db.session.commit()
        flash(f'Delivery on order {order.order_code} undone.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('orders'))


# ============================================================
# RETURNS MANAGEMENT
# ============================================================

@app.route('/returns')
@login_required
def returns():
    """List all returns + all orders so user can pick one to log a return against."""
    brand_filter = request.args.get('brand', 'ALL')
    q = request.args.get('q', '').strip()

    orders_q = Order.query
    if brand_filter in ('URBRAND', 'SURVACCI', 'AZIZ'):
        orders_q = orders_q.filter_by(brand=brand_filter)
    if q:
        like = f'%{q}%'
        orders_q = orders_q.filter(
            (Order.order_code.ilike(like)) |
            (Order.client_name.ilike(like)) |
            (Order.phone_number.ilike(like))
        )
    orders = orders_q.order_by(Order.created_at.desc()).all()

    all_returns = OrderReturn.query.order_by(OrderReturn.created_at.desc()).limit(50).all()
    total_returns_count = OrderReturn.query.count()
    total_returned_amount = db.session.query(db.func.coalesce(db.func.sum(OrderReturn.amount_refunded), 0)).scalar() or 0
    total_returned_qty = db.session.query(db.func.coalesce(db.func.sum(OrderReturn.quantity), 0)).scalar() or 0

    return render_template('returns.html',
                           orders=orders,
                           recent_returns=all_returns,
                           brand_filter=brand_filter,
                           q=q,
                           total_returns_count=total_returns_count,
                           total_returned_amount=total_returned_amount,
                           total_returned_qty=total_returned_qty)


@app.route('/returns/new/<int:order_id>', methods=['POST'])
@login_required
@can_add_required
def new_return(order_id):
    """Log returns against a given order with color+size granularity."""
    order = Order.query.get_or_404(order_id)
    reason = (request.form.get('reason') or '').strip()
    notes = (request.form.get('notes') or '').strip()
    created_any = False

    # Form fields look like: cell_qty[<item_id>][<color>][<size>] = quantity
    # We iterate the form keys to find them.
    import re as _re
    key_re = _re.compile(r'^cell_qty\[(\d+)\]\[([^\]]*)\]\[([^\]]*)\]$')
    for key, raw in request.form.items():
        m = key_re.match(key)
        if not m: continue
        item_id = int(m.group(1))
        color = m.group(2)
        size = m.group(3)
        try:
            qty = int(raw)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            continue

        item = OrderItem.query.get(item_id)
        if not item or item.order_id != order.id:
            continue

        # Compute already returned for this exact (color, size)
        already = sum(r.quantity for r in item.returns
                      if (r.color or '') == color and (r.size or '') == size)

        # Determine ordered qty for this cell
        try:
            raw_bd = item.custom_color_size_matrix if item.is_custom_product else item.color_size_breakdown
            breakdown = json.loads(raw_bd) if raw_bd else {}
        except (ValueError, TypeError):
            breakdown = {}
        if color and size and isinstance(breakdown, dict):
            ordered_cell = int(breakdown.get(color, {}).get(size, 0)) if isinstance(breakdown.get(color), dict) else 0
        else:
            # No breakdown — fall back to whole item
            ordered_cell = item.quantity

        max_returnable = max(0, ordered_cell - already)
        if max_returnable <= 0:
            continue
        if qty > max_returnable:
            label = f'{color or "—"} / {size or "—"}'
            item_name = item.product_type.name if item.product_type else (item.custom_product_name or 'item')
            flash(f'Cannot return {qty} of "{item_name}" ({label}) — only {max_returnable} remain.', 'warning')
            qty = max_returnable

        ret = OrderReturn(
            order_id=order.id,
            order_item_id=item.id,
            color=color or None,
            size=size or None,
            quantity=qty,
            amount_refunded=qty * (item.unit_price or 0),
            reason=reason,
            notes=notes,
            created_by=current_user.id
        )
        db.session.add(ret)
        created_any = True

    if not created_any:
        flash('No return quantities were entered.', 'warning')
        return redirect(url_for('returns'))

    try:
        db.session.commit()
        flash(f'Return recorded for order {order.order_code}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error saving return: {e}', 'danger')

    return redirect(url_for('returns'))


@app.route('/returns/<int:return_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_return(return_id):
    """Cancel/undo a return — Admin only."""
    ret = OrderReturn.query.get_or_404(return_id)
    code = ret.order.order_code if ret.order else '?'
    try:
        db.session.delete(ret)
        db.session.commit()
        flash(f'Return on order {code} cancelled.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error cancelling return: {e}', 'danger')
    return redirect(url_for('returns'))


@app.route('/api/order/<int:order_id>/items')
@login_required
def api_order_items(order_id):
    """Return JSON list of an order's items broken down by color × size with remaining qty."""
    order = Order.query.get_or_404(order_id)
    items = []
    for it in order.order_items:
        if it.is_custom_product:
            name = it.custom_product_name or 'Custom item'
            raw = it.custom_color_size_matrix or '{}'
        elif it.product_type:
            name = it.product_type.name
            raw = it.color_size_breakdown or '{}'
        else:
            name = 'Unknown'
            raw = '{}'

        try:
            breakdown = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            breakdown = {}

        # Sum of returns per (color, size) for this item
        returned_by_cell = {}
        for r in it.returns:
            key = (r.color or '', r.size or '')
            returned_by_cell[key] = returned_by_cell.get(key, 0) + r.quantity

        cells = []
        if breakdown and isinstance(breakdown, dict):
            for color, sizes in breakdown.items():
                if isinstance(sizes, dict):
                    for size, qty in sizes.items():
                        try:
                            qty = int(qty)
                        except (TypeError, ValueError):
                            qty = 0
                        if qty <= 0:
                            continue
                        already = returned_by_cell.get((color, size), 0)
                        cells.append({
                            'color': color,
                            'size': size,
                            'ordered': qty,
                            'returned': already,
                            'remaining': max(0, qty - already),
                        })

        # If no breakdown, fall back to a single cell representing the whole item
        if not cells:
            already_total = sum(returned_by_cell.values())
            cells.append({
                'color': '',
                'size': '',
                'ordered': it.quantity,
                'returned': already_total,
                'remaining': max(0, it.quantity - already_total),
            })

        item = {
            'id': it.id,
            'name': name,
            'quantity': it.quantity,
            'returned': it.returned_quantity,
            'remaining': it.quantity - it.returned_quantity,
            'cells': cells,
        }
        # Money is admin-only
        if current_user.is_admin():
            item['unit_price'] = it.unit_price
        items.append(item)

    order_data = {
        'id': order.id,
        'order_code': order.order_code,
        'client_name': order.client_name,
        'brand': order.brand,
    }
    if current_user.is_admin():
        order_data['total_amount'] = order.total_amount
        order_data['returned_amount'] = order.returned_amount
        order_data['net_amount'] = order.net_amount

    return jsonify({
        'success': True,
        'order': order_data,
        'items': items
    })


@app.route('/api/orders/search')
@login_required
@admin_required
def api_orders_search():
    """Quick-search orders for the Create Return picker."""
    q = (request.args.get('q') or '').strip()
    query = Order.query
    if q:
        like = f'%{q}%'
        query = query.filter(
            (Order.order_code.ilike(like)) |
            (Order.client_name.ilike(like)) |
            (Order.phone_number.ilike(like))
        )
    orders = query.order_by(Order.created_at.desc()).limit(50).all()
    return jsonify({
        'success': True,
        'orders': [{
            'id': o.id,
            'order_code': o.order_code,
            'client_name': o.client_name,
            'phone_number': o.phone_number,
            'brand': o.brand,
            'date': o.date.isoformat() if o.date else '',
            'total_amount': o.total_amount,
            'returned_amount': o.returned_amount,
            'net_amount': o.net_amount,
        } for o in orders]
    })


# Enhanced order management routes
def _client_orders(client):
    """Return all orders for a client by id OR by name fallback (legacy rows)."""
    return Order.query.filter(
        (Order.client_id == client.id) | (Order.client_name == client.name)
    ).all()


def _client_stats(client):
    """Compute KPI stats for a client based on their orders."""
    orders = _client_orders(client)
    total_revenue = sum(o.net_amount for o in orders)
    total_paid = sum(o.paid_amount for o in orders)
    outstanding = sum(o.remaining_amount for o in orders)
    total_orders = len(orders)
    total_pieces = sum(o.net_pieces for o in orders)
    last_order = max((o.date for o in orders if o.date), default=None)
    avg_order = (total_revenue / total_orders) if total_orders else 0
    return {
        'orders': orders,
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'total_paid': total_paid,
        'outstanding': outstanding,
        'total_pieces': total_pieces,
        'last_order': last_order,
        'avg_order': avg_order,
    }


@app.route('/clients', methods=['GET', 'POST'])
@login_required
def clients():
    form = ClientForm()
    if request.method == 'POST':
        if not current_user.can_add():
            flash('You do not have permission to add records.', 'danger')
            return redirect(url_for('clients'))
    if request.method == 'POST' and form.validate_on_submit():
        client = Client(
            name=form.name.data,
            phone_number=form.phone_number.data,
            email=form.email.data,
            address=form.address.data,
            notes=form.notes.data
        )
        db.session.add(client)
        db.session.commit()
        flash('Client added successfully!', 'success')
        return redirect(url_for('clients'))

    q = (request.args.get('q') or '').strip()
    sort = request.args.get('sort', 'name')  # name | revenue | outstanding | recent
    query = Client.query
    if q:
        like = f'%{q}%'
        query = query.filter(
            (Client.name.ilike(like)) |
            (Client.phone_number.ilike(like)) |
            (Client.email.ilike(like))
        )
    clients_list = query.all()

    rows = []
    for cli in clients_list:
        s = _client_stats(cli)
        rows.append({'client': cli, **s})

    # Sort
    if sort == 'revenue':
        rows.sort(key=lambda r: r['total_revenue'], reverse=True)
    elif sort == 'outstanding':
        rows.sort(key=lambda r: r['outstanding'], reverse=True)
    elif sort == 'recent':
        rows.sort(key=lambda r: r['last_order'] or datetime.min.date(), reverse=True)
    else:
        rows.sort(key=lambda r: (r['client'].name or '').lower())

    summary = {
        'total_clients': len(clients_list),
        'total_revenue': sum(r['total_revenue'] for r in rows),
        'total_outstanding': sum(r['outstanding'] for r in rows),
        'with_outstanding': sum(1 for r in rows if r['outstanding'] > 0),
    }

    return render_template('clients.html',
                           clients=clients_list,  # kept for backwards compat
                           rows=rows,
                           form=form,
                           q=q,
                           sort=sort,
                           summary=summary)


@app.route('/clients/<int:client_id>/profile')
@login_required
def client_profile(client_id):
    """Dedicated CRM profile for a single client."""
    client = Client.query.get_or_404(client_id)
    s = _client_stats(client)
    orders = sorted(s['orders'], key=lambda o: o.date or datetime.min.date(), reverse=True)

    # Monthly volume — last 12 months
    today = datetime.utcnow().date()
    months = []
    cursor = today.replace(day=1)
    for _ in range(12):
        months.append(cursor)
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    months.reverse()
    monthly = []
    for m_start in months:
        if m_start.month == 12:
            m_end = m_start.replace(year=m_start.year + 1, month=1)
        else:
            m_end = m_start.replace(month=m_start.month + 1)
        m_revenue = sum(o.net_amount for o in s['orders'] if o.date and m_start <= o.date < m_end)
        monthly.append({'label': m_start.strftime('%b %Y'), 'revenue': m_revenue})

    # Brand split
    brand_split = {}
    for o in s['orders']:
        brand_split.setdefault(o.brand or 'Other', 0)
        brand_split[o.brand or 'Other'] += o.net_amount

    return render_template('client_profile.html',
                           client=client,
                           stats=s,
                           orders=orders,
                           monthly=monthly,
                           brand_split=brand_split)

@app.route('/clients/<int:client_id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_client(client_id):
    client = Client.query.get_or_404(client_id)
    form = ClientForm(obj=client)

    if form.validate_on_submit():
        client.name = form.name.data
        client.phone_number = form.phone_number.data
        client.email = form.email.data
        client.address = form.address.data
        client.notes = form.notes.data

        try:
            db.session.commit()
            flash('Client updated successfully!', 'success')
            return redirect(url_for('clients'))
        except Exception as e:
            db.session.rollback()
            flash('Error updating client. Please try again.', 'danger')

    return render_template('edit_client.html', form=form, client=client)

@app.route('/clients/<int:client_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_client(client_id):
    client = Client.query.get_or_404(client_id)

    try:
        # Check if client has any orders
        if client.orders:
            flash('Cannot delete client with existing orders. Delete the orders first.', 'warning')
            return redirect(url_for('clients'))

        db.session.delete(client)
        db.session.commit()
        flash('Client deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deleting client. Please try again.', 'danger')

    return redirect(url_for('clients'))

@app.route('/enhanced-order', methods=['GET', 'POST'])
@login_required
@can_add_required
def enhanced_order():
    form = OrderForm()
    products = ProductType.query.all()
    
    if request.method == 'POST':
        # Handle form submission manually to process order items
        # Generate order code if not provided
        order_code = request.form.get('order_code') or Order.generate_order_code()
        
        # Handle client selection or creation
        client_id = request.form.get('client_id')
        client_id = int(client_id) if client_id and client_id != '0' else None
        client_name = request.form.get('client_name')
        
        if not client_id and client_name:
            # Create new client if name provided but no client selected
            client = Client(
                name=client_name,
                phone_number=request.form.get('phone_number'),
                email=request.form.get('email', ''),
                address=request.form.get('address', '')
            )
            db.session.add(client)
            db.session.flush()  # Get the ID
            client_id = client.id
        
        # Create order
        order = Order(
            order_code=order_code,
            client_id=client_id,
            client_name=client_name,
            phone_number=request.form.get('phone_number'),
            date=datetime.strptime(request.form.get('date'), '%Y-%m-%d').date(),
            is_printed=bool(request.form.get('is_printed')),
            paid_amount=float(request.form.get('paid_amount', 0)),
            remaining_amount=float(request.form.get('remaining_amount', 0)),
            brand=request.form.get('brand'),
            notes=request.form.get('notes', ''),
            created_by=current_user.id
        )
        
        db.session.add(order)
        db.session.flush()  # Get order ID
        
        # Process order items from the order_items JSON data
        order_items_data = request.form.get('order_items_data')
        if order_items_data:
            try:
                items = json.loads(order_items_data)
                total_pieces = 0
                
                for item_data in items:
                    if item_data.get('is_custom'):
                        # Custom product with color-size matrix
                        order_item = OrderItem(
                            order_id=order.id,
                            product_type_id=None,
                            quantity=int(item_data['quantity']),
                            unit_price=float(item_data['unit_price']),
                            is_custom_product=True,
                            custom_product_name=item_data['product_name'],
                            custom_product_description=item_data.get('description', ''),
                            custom_color_size_matrix=item_data.get('color_size_matrix', '{}')
                        )
                    else:
                        # Regular product
                        order_item = OrderItem(
                            order_id=order.id,
                            product_type_id=int(item_data['product_type_id']),
                            quantity=int(item_data['quantity']),
                            unit_price=float(item_data['unit_price']),
                            color_size_breakdown=item_data.get('color_size_breakdown', '{}')
                        )
                        
                        # Update inventory for regular products
                        if item_data.get('color_size_breakdown'):
                            breakdown = json.loads(item_data['color_size_breakdown'])
                            storage_type = 'AZIZ' if order.brand == 'AZIZ' else 'SHARED'
                            
                            for color, sizes in breakdown.items():
                                for size, qty in sizes.items():
                                    if qty > 0:
                                        ColorSizeInventory.update_inventory(
                                            int(item_data['product_type_id']),
                                            storage_type,
                                            color,
                                            size,
                                            -qty  # Negative to reduce stock
                                        )
                    
                    db.session.add(order_item)
                    total_pieces += int(item_data['quantity'])
                
                # Update order total pieces
                order.total_pieces = total_pieces
                
            except (json.JSONDecodeError, KeyError, ValueError) as e:
                flash(f'Error processing order items: {str(e)}', 'danger')
                db.session.rollback()
                return render_template('enhanced_order_form.html', form=form, products=products)
        
        try:
            db.session.commit()
            flash('Order created successfully!', 'success')
            return redirect(url_for('orders'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error creating order: {str(e)}', 'danger')
    
    return render_template('enhanced_order_form.html', form=form, products=products)

@app.route('/color-size-inventory', methods=['GET', 'POST'])
@login_required
def color_size_inventory():
    form = ColorSizeInventoryForm()
    return render_template('color_size_inventory.html', form=form)

# API Endpoints for AJAX functionality
@app.route('/api/client/<int:client_id>')
@login_required
def api_get_client(client_id):
    client = Client.query.get_or_404(client_id)
    return jsonify({
        'id': client.id,
        'name': client.name,
        'phone_number': client.phone_number,
        'email': client.email,
        'address': client.address
    })

@app.route('/api/clients', methods=['POST'])
@login_required
@can_add_required
def api_create_client():
    data = request.get_json()
    
    try:
        client = Client(
            name=data['name'],
            phone_number=data['phone_number'],
            email=data.get('email', ''),
            address=data.get('address', '')
        )
        db.session.add(client)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'client': {
                'id': client.id,
                'name': client.name,
                'phone_number': client.phone_number
            }
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})



@app.route('/api/inventory/save', methods=['POST'])
@login_required
@admin_required
def api_save_inventory():
    data = request.get_json()
    
    try:
        product_id = data['product_id']
        storage_type = data['storage_type']
        inventory_data = data['inventory']
        
        # Clear existing inventory for this product/storage combination
        ColorSizeInventory.query.filter_by(
            product_type_id=product_id,
            storage_type=storage_type
        ).delete()
        
        # Add new inventory records
        for color, sizes in inventory_data.items():
            for size, quantity in sizes.items():
                if quantity > 0:  # Only save non-zero quantities
                    inventory = ColorSizeInventory(
                        product_type_id=product_id,
                        storage_type=storage_type,
                        color=color,
                        size=size if size != 'None' else None,
                        quantity=quantity
                    )
                    db.session.add(inventory)
        
        db.session.commit()
        return jsonify({'success': True})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)})



@app.route('/products')
@login_required
def products():
    form = ProductTypeForm()
    products = ProductType.query.all()
    return render_template('products.html', form=form, products=products)

@app.route('/products/new', methods=['GET', 'POST'])
@login_required
@can_add_required
def new_product():
    if request.method == 'POST':
        try:
            # Get form data from the modal form
            name = request.form.get('name')
            cost_price = float(request.form.get('cost_price', 0))
            selling_price = float(request.form.get('selling_price', 0))
            brand_group = request.form.get('brand_group')
            
            # Get selected colors and sizes from checkboxes
            selected_colors = request.form.getlist('available_colors')
            selected_sizes = request.form.getlist('available_sizes')
            
            # Validate required fields
            if not name or not brand_group or selling_price <= 0:
                flash('Please fill in all required fields with valid values.', 'danger')
                return redirect(url_for('products'))
            
            if not selected_colors or not selected_sizes:
                flash('Please select at least one color and one size.', 'danger')
                return redirect(url_for('products'))
            
            # Create new product
            product = ProductType(
                name=name,
                selling_price=selling_price,
                brand_group=brand_group,
                available_colors=','.join(selected_colors),
                available_sizes=','.join(selected_sizes)
            )
            db.session.add(product)
            db.session.commit()
            
            # Create initial inventory records
            storage_type = 'SHARED' if brand_group == 'SHARED' else 'AZIZ'
            inventory = Inventory(
                product_type_id=product.id,
                storage_type=storage_type,
                quantity=0
            )
            db.session.add(inventory)
            db.session.commit()
            
            flash('Product created successfully!', 'success')
            return redirect(url_for('products'))
            
        except Exception as e:
            db.session.rollback()
            flash('Error creating product. Please try again.', 'danger')
            return redirect(url_for('products'))
    
    # Handle GET request - redirect to products page
    return redirect(url_for('products'))

@app.route('/products/<int:id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_product(id):
    product = ProductType.query.get_or_404(id)
    try:
        name = (request.form.get('name') or '').strip()
        selling_price = float(request.form.get('selling_price') or 0)
        brand_group = (request.form.get('brand_group') or '').strip()
        # Accept any colors/sizes (including custom typed-in ones) — read raw lists
        selected_colors = [c.strip() for c in request.form.getlist('available_colors') if c.strip()]
        selected_sizes = [s.strip() for s in request.form.getlist('available_sizes') if s.strip()]
        # De-duplicate while preserving order
        seen_c, dedup_colors = set(), []
        for c in selected_colors:
            if c not in seen_c: dedup_colors.append(c); seen_c.add(c)
        seen_s, dedup_sizes = set(), []
        for s in selected_sizes:
            if s not in seen_s: dedup_sizes.append(s); seen_s.add(s)

        if not name or selling_price < 0 or brand_group not in ('SHARED', 'AZIZ'):
            flash('Please fill in name, brand group, and a valid selling price.', 'warning')
            return redirect(url_for('products'))

        product.name = name
        product.selling_price = selling_price
        product.brand_group = brand_group
        product.available_colors = ','.join(dedup_colors)
        product.available_sizes = ','.join(dedup_sizes)
        db.session.commit()
        flash('Product updated successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error updating product: {e}', 'danger')
    return redirect(url_for('products'))

@app.route('/products/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_product(id):
    product = ProductType.query.get_or_404(id)

    # Check if product is used in any orders
    if product.order_items:
        flash('Cannot delete product as it is used in existing orders!', 'danger')
        return redirect(url_for('products'))
    
    try:
        # Delete related inventory records first
        Inventory.query.filter_by(product_type_id=id).delete()
        
        # Delete related stock movements
        StockMovement.query.filter_by(product_type_id=id).delete()
        
        # Now delete the product
        db.session.delete(product)
        db.session.commit()
        flash('Product deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deleting product. Please try again.', 'danger')
    
    return redirect(url_for('products'))

@app.route('/api/products/<int:id>')
@login_required
@admin_required
def get_product_api(id):
    """API endpoint to get product data for editing"""
    product = ProductType.query.get_or_404(id)
    
    return jsonify({
        'success': True,
        'product': {
            'id': product.id,
            'name': product.name,
            'cost_price': product.cost_price,
            'selling_price': product.selling_price,
            'brand_group': product.brand_group,
            'available_colors': product.available_colors,
            'available_sizes': product.available_sizes
        }
    })

@app.route('/export')
@login_required
@admin_required
def export():
    return render_template('export.html')

@app.route('/transfers', methods=['GET', 'POST'])
@login_required
@admin_required
def transfers():
    """Money transfers tracking page - Admin only"""
    from models import MoneyTransfer
    from forms import MoneyTransferForm
    from datetime import date, datetime
    from sqlalchemy import func
    
    form = MoneyTransferForm()
    
    if form.validate_on_submit():
        transfer = MoneyTransfer(
            sender_name=form.sender_name.data,
            sender_phone=form.sender_phone.data,
            amount=form.amount.data,
            reason=form.reason.data,
            date=form.date.data,
            notes=form.notes.data,
            created_by=current_user.id
        )
        
        try:
            db.session.add(transfer)
            db.session.commit()
            flash('Money transfer recorded successfully!', 'success')
            return redirect(url_for('transfers'))
        except Exception as e:
            db.session.rollback()
            flash('Error recording transfer. Please try again.', 'danger')
    
    # Get all transfers
    transfers = MoneyTransfer.query.order_by(MoneyTransfer.date.desc()).all()
    
    # Calculate summary statistics
    today = date.today()
    today_total = db.session.query(func.sum(MoneyTransfer.amount)).filter(
        MoneyTransfer.date == today
    ).scalar() or 0
    
    month_total = db.session.query(func.sum(MoneyTransfer.amount)).filter(
        func.extract('month', MoneyTransfer.date) == today.month,
        func.extract('year', MoneyTransfer.date) == today.year
    ).scalar() or 0
    
    total_count = MoneyTransfer.query.count()
    all_time_total = db.session.query(func.sum(MoneyTransfer.amount)).scalar() or 0
    
    return render_template('transfers.html', 
                         form=form,
                         transfers=transfers,
                         today_total=today_total,
                         month_total=month_total,
                         total_count=total_count,
                         all_time_total=all_time_total)

@app.route('/transfers/<int:transfer_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_transfer(transfer_id):
    """Delete a money transfer record - Admin only"""
    from models import MoneyTransfer
    
    transfer = MoneyTransfer.query.get_or_404(transfer_id)
    
    try:
        db.session.delete(transfer)
        db.session.commit()
        flash('Transfer deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deleting transfer. Please try again.', 'danger')
    
    return redirect(url_for('transfers'))


@app.route('/stock-audit')
@login_required
@admin_required
def stock_audit():
    """List of past stock audits (الجرد)."""
    audits = StockAudit.query.order_by(StockAudit.date.desc(), StockAudit.id.desc()).all()
    last_audit = audits[0] if audits else None
    return render_template('stock_audit.html', audits=audits, last_audit=last_audit)


@app.route('/stock-audit/new', methods=['GET', 'POST'])
@login_required
@admin_required
def new_stock_audit():
    """Create a new weekly stock audit. Pre-fills system quantities; admin types real counts."""
    if request.method == 'POST':
        title = (request.form.get('title') or f"Audit — {date.today().isoformat()}").strip()
        notes = (request.form.get('notes') or '').strip()
        audit_date_str = request.form.get('date') or date.today().isoformat()
        try:
            audit_date = datetime.strptime(audit_date_str, '%Y-%m-%d').date()
        except ValueError:
            audit_date = date.today()

        audit = StockAudit(
            date=audit_date,
            title=title,
            notes=notes,
            created_by=current_user.id,
        )
        db.session.add(audit)
        db.session.flush()

        # Iterate every ColorSizeInventory row and record system vs real
        rows = ColorSizeInventory.query.all()
        for inv in rows:
            key = f"real_{inv.id}"
            raw = request.form.get(key, '').strip()
            if raw == '':
                continue  # admin skipped this row
            try:
                real_q = int(raw)
            except ValueError:
                continue
            sys_q = inv.quantity or 0
            item = StockAuditItem(
                audit_id=audit.id,
                product_type_id=inv.product_type_id,
                storage_type=inv.storage_type,
                color=inv.color,
                size=inv.size,
                system_quantity=sys_q,
                real_quantity=real_q,
                discrepancy=sys_q - real_q,
            )
            db.session.add(item)

        db.session.commit()
        flash('Stock audit saved! / تم حفظ الجرد', 'success')
        return redirect(url_for('view_stock_audit', audit_id=audit.id))

    # GET — build the form grouped by product
    inventory_rows = (
        ColorSizeInventory.query
        .join(ProductType, ColorSizeInventory.product_type_id == ProductType.id)
        .order_by(ProductType.name, ColorSizeInventory.storage_type,
                  ColorSizeInventory.color, ColorSizeInventory.size)
        .all()
    )
    # group by product
    grouped = {}
    for inv in inventory_rows:
        pname = inv.product_type.name if inv.product_type else 'Unknown'
        grouped.setdefault(pname, []).append(inv)

    return render_template(
        'new_stock_audit.html',
        grouped=grouped,
        today=date.today(),
    )


@app.route('/stock-audit/<int:audit_id>')
@login_required
@admin_required
def view_stock_audit(audit_id):
    """View results of a stock audit, with shortage alerts."""
    audit = StockAudit.query.get_or_404(audit_id)
    items = sorted(
        audit.items,
        key=lambda x: (abs(x.discrepancy), x.product_type.name if x.product_type else ''),
        reverse=True,
    )
    shortages = [i for i in items if i.discrepancy > 0]
    overages = [i for i in items if i.discrepancy < 0]
    return render_template(
        'view_stock_audit.html',
        audit=audit,
        items=items,
        shortages=shortages,
        overages=overages,
    )


@app.route('/stock-audit/<int:audit_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_stock_audit(audit_id):
    audit = StockAudit.query.get_or_404(audit_id)
    db.session.delete(audit)
    db.session.commit()
    flash('Audit deleted / تم حذف الجرد', 'success')
    return redirect(url_for('stock_audit'))


@app.route('/export/csv')
@login_required
@admin_required
def export_csv():
    brand = request.args.get('brand', '')
    csv_data = export_data_csv(brand)
    
    response = make_response(csv_data)
    response.headers['Content-Type'] = 'text/csv'
    filename = f'{brand}_data.csv' if brand else 'all_data.csv'
    response.headers['Content-Disposition'] = f'attachment; filename={filename}'
    
    return response

@app.route('/storage')
@login_required
def storage():
    """Enhanced Storage Management with color/size tracking"""
    from models import ProductType
    
    # Get all products for enhanced storage
    products = ProductType.query.all()
    
    return render_template('storage.html', products=products)

@app.route('/storage/adjust', methods=['POST'])
@login_required
@admin_required
def adjust_stock():
    """Adjust stock levels"""
    from models import Inventory, StockMovement
    
    try:
        product_id = int(request.form.get('product_id') or 0)
        quantity = int(request.form.get('quantity') or 0)
    except (TypeError, ValueError):
        flash('Invalid product or quantity.', 'error')
        return redirect(url_for('storage'))
    storage_type = request.form.get('storage_type')
    adjustment_type = request.form.get('adjustment_type')
    notes = request.form.get('notes', '')
    if not product_id or not storage_type or not adjustment_type:
        flash('Missing required fields.', 'error')
        return redirect(url_for('storage'))
    
    try:
        # Get or create inventory record
        inventory = Inventory.query.filter_by(
            product_type_id=product_id,
            storage_type=storage_type
        ).first()
        
        if not inventory:
            inventory = Inventory(
                product_type_id=product_id,
                storage_type=storage_type,
                quantity=0
            )
            db.session.add(inventory)
        
        # Apply adjustment
        if adjustment_type == 'ADD':
            inventory.quantity += quantity
        elif adjustment_type == 'REMOVE':
            if inventory.quantity >= quantity:
                inventory.quantity -= quantity
            else:
                flash(f'Not enough stock to remove {quantity} items. Current stock: {inventory.quantity}', 'error')
                return redirect(url_for('storage'))
        
        inventory.updated_at = datetime.utcnow()
        
        # Create stock movement record
        movement = StockMovement(
            product_type_id=product_id,
            storage_type=storage_type,
            movement_type=adjustment_type,
            quantity=quantity,
            notes=notes,
            created_by=current_user.id
        )
        db.session.add(movement)
        
        db.session.commit()
        flash(f'Stock {adjustment_type.lower()}ed successfully!', 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Error updating stock: {str(e)}', 'error')
    
    return redirect(url_for('storage'))

@app.route('/api/client/<int:client_id>')
@login_required
def get_client_details(client_id):
    """Get client details for auto-filling order form"""
    try:
        client = Client.query.get_or_404(client_id)
        return jsonify({
            'success': True,
            'client': {
                'id': client.id,
                'name': client.name,
                'phone_number': client.phone_number,
                'email': client.email,
                'address': client.address
            }
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e)
        })

@app.route('/api/inventory/<int:product_id>')
@login_required
def get_inventory(product_id):
    """Get existing inventory data for a product"""
    from models import ColorSizeInventory
    
    try:
        inventory_records = ColorSizeInventory.query.filter_by(product_type_id=product_id).all()
        inventory_data = {}
        
        for record in inventory_records:
            key = f"{record.color}-{record.size}"
            inventory_data[key] = record.quantity
            
        return jsonify({
            'success': True,
            'inventory': inventory_data
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e)
        })

@app.route('/api/inventory/<int:product_id>/<storage_type>')
@login_required  
@csrf.exempt
def get_product_inventory_by_storage(product_id, storage_type):
    """Get available inventory for a product by storage type for order form"""
    from models import ColorSizeInventory, ProductType
    
    try:
        # Get product info
        product = ProductType.query.get_or_404(product_id)
        
        # Get inventory records for this product and storage type
        inventory_records = ColorSizeInventory.query.filter_by(
            product_type_id=product_id,
            storage_type=storage_type
        ).all()
        
        # Organize by color and size
        inventory_data = {}
        for record in inventory_records:
            color = record.color
            size = record.size or 'One Size'
            
            if color not in inventory_data:
                inventory_data[color] = {}
            inventory_data[color][size] = record.quantity
            
        return jsonify({
            'success': True,
            'product_name': product.name,
            'available_colors': product.get_colors_list(),
            'available_sizes': product.get_sizes_list(),
            'inventory': inventory_data
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': str(e)
        })

@app.route('/api/save-inventory', methods=['POST'])
@login_required
@admin_required
@csrf.exempt
def save_inventory():
    """Save inventory data for color/size combinations"""
    from models import ColorSizeInventory
    from flask_wtf.csrf import validate_csrf
    from flask import request
    
    try:
        data = request.get_json()
        product_id = data.get('product_id')
        storage_type = data.get('storage_type')
        inventory = data.get('inventory', {})
        
        # Delete existing inventory records for this product
        ColorSizeInventory.query.filter_by(product_type_id=product_id).delete()
        
        # Save new inventory data
        for key, quantity in inventory.items():
            if quantity > 0:  # Only save non-zero quantities
                color, size = key.split('-', 1)
                
                inventory_record = ColorSizeInventory(
                    product_type_id=product_id,
                    color=color,
                    size=size,
                    quantity=quantity,
                    storage_type=storage_type
                )
                db.session.add(inventory_record)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Inventory saved successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'message': str(e)
        })

@app.route('/expenses')
@app.route('/expenses/<brand>')
@login_required
@admin_required
def expenses(brand='URBRAND'):
    """Expenses management page"""
    from models import Expense
    from forms import ExpenseForm
    from datetime import datetime, timedelta
    from sqlalchemy import func, extract
    
    if brand not in ['URBRAND', 'SURVACCI', 'AZIZ']:
        brand = 'URBRAND'
    
    # Get all expenses for selected brand
    expense_list = Expense.query.filter_by(brand=brand).order_by(Expense.date.desc()).all()
    
    # Calculate statistics
    total_expenses = sum(expense.amount for expense in expense_list)
    brand_expenses = total_expenses
    
    # Current month expenses
    current_month = datetime.now().month
    current_year = datetime.now().year
    monthly_expenses = sum(
        expense.amount for expense in expense_list 
        if expense.date.month == current_month and expense.date.year == current_year
    )
    
    # Calculate average monthly expenses
    if expense_list:
        # Group expenses by month
        monthly_totals = {}
        for expense in expense_list:
            month_key = f"{expense.date.year}-{expense.date.month:02d}"
            if month_key not in monthly_totals:
                monthly_totals[month_key] = 0
            monthly_totals[month_key] += expense.amount
        
        average_monthly = sum(monthly_totals.values()) / len(monthly_totals) if monthly_totals else 0
    else:
        average_monthly = 0
    
    # Get total expenses across all brands for comparison
    all_expenses = Expense.query.all()
    total_all_brands = sum(expense.amount for expense in all_expenses)
    
    form = ExpenseForm()
    form.brand.data = brand
    
    return render_template('expenses.html', 
                         expenses=expense_list, 
                         total_expenses=total_all_brands,
                         monthly_expenses=monthly_expenses,
                         average_monthly=average_monthly,
                         brand_expenses=brand_expenses,
                         selected_brand=brand,
                         form=form)

@app.route('/expenses/new', methods=['POST'])
@login_required
@can_add_required
def new_expense():
    """Create a new expense"""
    from models import Expense
    from datetime import datetime
    
    try:
        # Get form data directly from request
        name = request.form.get('name')
        amount = float(request.form.get('amount')) if request.form.get('amount') else 0.0
        date_str = request.form.get('date')
        brand = request.form.get('brand')
        notes = request.form.get('notes', '')
        
        # Parse date
        date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.today().date()
        
        # Validate required fields
        if not all([name, amount > 0, brand]):
            flash('Please fill in all required fields.', 'danger')
            return redirect(url_for('expenses', brand=brand or 'URBRAND'))
        
        if brand not in ['URBRAND', 'SURVACCI', 'AZIZ']:
            flash('Invalid brand selected.', 'danger')
            return redirect(url_for('expenses', brand='URBRAND'))
        
        # Create expense
        expense = Expense(
            name=name,
            amount=amount,
            date=date,
            brand=brand,
            notes=notes,
            created_by=current_user.id
        )
        db.session.add(expense)
        db.session.commit()
        flash('Expense added successfully!', 'success')
        return redirect(url_for('expenses', brand=brand))
        
    except Exception as e:
        db.session.rollback()
        flash('Error creating expense. Please try again.', 'danger')
        return redirect(url_for('expenses', brand=request.form.get('brand', 'URBRAND')))
    
    return redirect(url_for('expenses'))

@app.route('/expenses/<int:id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_expense(id):
    """Edit an existing expense"""
    from models import Expense
    from datetime import datetime

    expense = Expense.query.get_or_404(id)
    try:
        name = request.form.get('name')
        amount = float(request.form.get('amount')) if request.form.get('amount') else 0.0
        date_str = request.form.get('date')
        brand = request.form.get('brand')
        notes = request.form.get('notes', '')

        if not all([name, amount > 0, brand]) or brand not in ['URBRAND', 'SURVACCI', 'AZIZ']:
            flash('Please fill in all required fields correctly.', 'danger')
            return redirect(url_for('expenses', brand=expense.brand))

        expense.name = name
        expense.amount = amount
        expense.date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else expense.date
        expense.brand = brand
        expense.notes = notes
        db.session.commit()
        flash('Expense updated successfully!', 'success')
        return redirect(url_for('expenses', brand=brand))
    except Exception:
        db.session.rollback()
        flash('Error updating expense. Please try again.', 'danger')
        return redirect(url_for('expenses', brand=expense.brand))


@app.route('/expenses/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_expense(id):
    """Delete an expense - Admin only"""
    from models import Expense
    
    expense = Expense.query.get_or_404(id)
    brand = expense.brand
    db.session.delete(expense)
    db.session.commit()
    flash('Expense deleted successfully!', 'success')
    return redirect(url_for('expenses', brand=brand))

@app.route('/expenses/export/<brand>')
@login_required
@admin_required
def export_expenses_csv(brand):
    """Export expenses to CSV"""
    from models import Expense
    import csv
    from io import StringIO
    
    expense_list = Expense.query.filter_by(brand=brand).order_by(Expense.date.desc()).all()
    
    output = StringIO()
    writer = csv.writer(output)
    
    writer.writerow(['Date', 'Expense Name', 'Amount (EGP)', 'Notes', 'Created At'])
    
    for expense in expense_list:
        writer.writerow([
            expense.date.strftime('%Y-%m-%d'),
            expense.name,
            f"{expense.amount:.2f}",
            expense.notes,
            expense.created_at.strftime('%Y-%m-%d %H:%M')
        ])
    
    output.seek(0)
    filename = f'{brand}_expenses_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
    
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = f'attachment; filename={filename}'
    
    return response

@app.route('/api/product/<int:product_id>/colors')
@login_required
def get_product_colors(product_id):
    """API endpoint to get available colors for a product"""
    from models import ProductType
    
    product = ProductType.query.get_or_404(product_id)
    colors = [color.strip() for color in product.available_colors.split(',') if color.strip()]
    
    return jsonify({'colors': colors})

@app.route('/api/product/<int:product_id>/sizes')
@login_required
def get_product_sizes(product_id):
    """API endpoint to get available sizes for a product"""
    from models import ProductType
    
    product = ProductType.query.get_or_404(product_id)
    sizes = [size.strip() for size in product.available_sizes.split(',') if size.strip()]
    
    return jsonify({'sizes': sizes})

@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    """User profile page to update username and password"""
    form = UserProfileForm(current_user.username, current_user.email)
    
    if form.validate_on_submit():
        # Verify current password
        if not check_password_hash(current_user.password_hash, form.current_password.data):
            flash('Current password is incorrect', 'danger')
            return render_template('profile.html', form=form)
        
        # Update username and email
        current_user.username = form.username.data
        current_user.email = form.email.data
        
        # Update password if provided
        if form.new_password.data:
            current_user.password_hash = generate_password_hash(form.new_password.data)
        
        try:
            db.session.commit()
            flash('Profile updated successfully!', 'success')
            return redirect(url_for('profile'))
        except Exception as e:
            db.session.rollback()
            flash('Error updating profile. Please try again.', 'danger')
    
    # Pre-populate form with current user data
    form.username.data = current_user.username
    form.email.data = current_user.email
    
    return render_template('profile.html', form=form)


# User Management Routes (Admin Only)

@app.route('/users', methods=['GET', 'POST'])
@login_required
@admin_required
def user_management():
    """User management page - Admin only"""
    users = User.query.filter(~User.username.in_(HIDDEN_USERNAMES)).all()

    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        role = request.form.get('role', 'worker')
        if role not in ('admin', 'worker', 'user'):
            role = 'worker'

        # Validate input
        if not username or not email or not password:
            flash('All fields are required', 'danger')
            return redirect(url_for('user_management'))

        # Check if username or email already exists
        if User.query.filter_by(username=username).first():
            flash('Username already exists', 'danger')
            return redirect(url_for('user_management'))

        if User.query.filter_by(email=email).first():
            flash('Email already exists', 'danger')
            return redirect(url_for('user_management'))

        # Create new user
        new_user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            role=role
        )

        try:
            db.session.add(new_user)
            db.session.commit()
            flash(f'User "{username}" created successfully!', 'success')
        except Exception as e:
            db.session.rollback()
            flash('Error creating user. Please try again.', 'danger')

        return redirect(url_for('user_management'))

    return render_template('user_management.html', users=users)


@app.route('/users/<int:user_id>/edit', methods=['POST'])
@login_required
@admin_required
def edit_user(user_id):
    """Edit user - Admin only"""
    user = User.query.get_or_404(user_id)
    if user.username in HIDDEN_USERNAMES:
        abort(404)

    # Prevent editing own admin status
    if user.id == current_user.id:
        flash('You cannot change your own role', 'warning')
        return redirect(url_for('user_management'))

    role = request.form.get('role', 'worker')
    if role not in ('admin', 'worker', 'user'):
        role = 'worker'
    user.role = role

    try:
        db.session.commit()
        flash(f'User "{user.username}" updated successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error updating user. Please try again.', 'danger')

    return redirect(url_for('user_management'))


@app.route('/users/<int:user_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_user(user_id):
    """Delete user - Admin only"""
    user = User.query.get_or_404(user_id)
    if user.username in HIDDEN_USERNAMES:
        abort(404)

    # Prevent deleting yourself
    if user.id == current_user.id:
        flash('You cannot delete your own account', 'danger')
        return redirect(url_for('user_management'))

    try:
        db.session.delete(user)
        db.session.commit()
        flash(f'User "{user.username}" deleted successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deleting user. Please try again.', 'danger')

    return redirect(url_for('user_management'))


@app.route('/users/<int:user_id>/reset-password', methods=['POST'])
@login_required
@admin_required
def reset_user_password(user_id):
    """Reset user password - Admin only"""
    user = User.query.get_or_404(user_id)
    if user.username in HIDDEN_USERNAMES:
        abort(404)
    new_password = request.form.get('new_password')

    if not new_password:
        flash('Password is required', 'danger')
        return redirect(url_for('user_management'))

    user.password_hash = generate_password_hash(new_password)

    try:
        db.session.commit()
        flash(f'Password reset for "{user.username}"', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error resetting password. Please try again.', 'danger')

    return redirect(url_for('user_management'))


# Worker Management Routes

@app.route('/workers')
@login_required
@admin_required
def workers():
    """Workers management page"""
    workers = Worker.query.filter_by(is_active=True).all()
    
    # Calculate monthly stats for each worker
    today = datetime.utcnow().date()
    start_of_month = today.replace(day=1)
    
    worker_stats = []
    for worker in workers:
        attendances = WorkerAttendance.query.filter(
            WorkerAttendance.worker_id == worker.id,
            WorkerAttendance.date >= start_of_month,
            WorkerAttendance.date <= today
        ).all()
        
        total_days = len([a for a in attendances if a.present])
        total_salary = sum(a.calculate_daily_pay() for a in attendances)
        total_overtime = sum(a.overtime_hours for a in attendances)
        
        worker_stats.append({
            'worker': worker,
            'days_worked': total_days,
            'total_salary': total_salary,
            'total_overtime': total_overtime
        })
    
    # Eligible login accounts for the "linked user" picker in the modal
    used_user_ids = {w.linked_user_id for w in Worker.query.filter(Worker.linked_user_id.isnot(None)).all()}
    eligible_users = [u for u in User.query.filter(User.role != 'admin').order_by(User.username).all() if u.id not in used_user_ids]
    return render_template('workers.html', workers=workers, worker_stats=worker_stats, eligible_users=eligible_users)


@app.route('/workers/new', methods=['GET', 'POST'])
@login_required
@can_add_required
def new_worker():
    """Add a new worker"""
    from models import Worker
    form = WorkerForm()

    if request.method == 'POST' and not form.validate():
        # Surface validation errors so the user knows why save failed
        for field, errors in form.errors.items():
            for err in errors:
                flash(f'{field}: {err}', 'danger')

    if form.validate_on_submit():
        try:
            # Create worker
            worker = Worker(
                name=form.name.data,
                phone_number=form.phone_number.data,
                daily_salary=form.daily_salary.data,
                overtime_rate=form.overtime_rate.data,
                department=form.department.data,
                assigned_brand=form.assigned_brand.data,
                piece_rate_enabled=form.piece_rate_enabled.data,
                tier1_threshold=form.tier1_threshold.data,
                tier1_rate=form.tier1_rate.data,
                tier2_threshold=form.tier2_threshold.data,
                tier2_rate=form.tier2_rate.data,
                tier3_threshold=form.tier3_threshold.data,
                tier3_rate=form.tier3_rate.data,
                tier4_rate=form.tier4_rate.data,
                position=form.position.data,
                hire_date=form.hire_date.data,
                is_active=form.is_active.data,
                linked_user_id=(form.linked_user_id.data or None) if form.linked_user_id.data else None,
                notes=form.notes.data,
                created_by=current_user.id
            )

            db.session.add(worker)
            db.session.commit()
            
            flash(f'Worker {form.name.data} added successfully!', 'success')
            return redirect(url_for('workers'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error adding worker: {str(e)}', 'danger')
    
    return render_template('worker_form.html', form=form, title='Add New Worker')


@app.route('/workers/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_worker(id):
    """Edit a worker"""
    worker = Worker.query.get_or_404(id)
    form = WorkerForm(obj=worker)
    
    if form.validate_on_submit():
        worker.name = form.name.data
        worker.phone_number = form.phone_number.data
        worker.daily_salary = form.daily_salary.data
        worker.overtime_rate = form.overtime_rate.data
        worker.department = form.department.data
        worker.assigned_brand = form.assigned_brand.data
        worker.piece_rate_enabled = form.piece_rate_enabled.data
        worker.tier1_threshold = form.tier1_threshold.data
        worker.tier1_rate = form.tier1_rate.data
        worker.tier2_threshold = form.tier2_threshold.data
        worker.tier2_rate = form.tier2_rate.data
        worker.tier3_threshold = form.tier3_threshold.data
        worker.tier3_rate = form.tier3_rate.data
        worker.tier4_rate = form.tier4_rate.data
        worker.position = form.position.data
        worker.hire_date = form.hire_date.data
        worker.is_active = form.is_active.data
        worker.linked_user_id = (form.linked_user_id.data or None) if form.linked_user_id.data else None
        worker.notes = form.notes.data
        
        try:
            db.session.commit()
            flash('Worker updated successfully', 'success')
            return redirect(url_for('workers'))
        except Exception as e:
            db.session.rollback()
            flash('Error updating worker', 'danger')
    
    return render_template('worker_form.html', form=form, worker=worker, title="Edit Worker")


@app.route('/workers/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_worker(id):
    """Deactivate a worker - Admin only"""
    worker = Worker.query.get_or_404(id)
    worker.is_active = False
    
    try:
        db.session.commit()
        flash('Worker deactivated successfully', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deactivating worker', 'danger')
    
    return redirect(url_for('workers'))


@app.route('/attendance')
@login_required
@admin_required
def attendance():
    """Attendance overview — one card per worker. Click a worker to see their
    full daily clock-in / clock-out history."""
    today = datetime.utcnow().date()
    start_of_month = today.replace(day=1)

    workers = Worker.query.filter_by(is_active=True).order_by(Worker.name).all()

    rows = []
    for w in workers:
        att_today = WorkerAttendance.query.filter_by(worker_id=w.id, date=today).first()
        days_present = WorkerAttendance.query.filter(
            WorkerAttendance.worker_id == w.id,
            WorkerAttendance.date >= start_of_month,
            WorkerAttendance.date <= today,
            WorkerAttendance.present == True
        ).count()
        if att_today and att_today.clock_in_at and not att_today.clock_out_at:
            status = 'in'        # currently at work
        elif att_today and att_today.clock_out_at:
            status = 'out'       # came and left
        else:
            status = 'absent'    # no clock-in today
        rows.append({
            'worker': w,
            'today': att_today,
            'days_present': days_present,
            'status': status,
        })

    return render_template('attendance.html', rows=rows, today=today)


@app.route('/attendance/worker/<int:worker_id>')
@login_required
@admin_required
def attendance_worker(worker_id):
    """Full per-worker attendance history — every day with clock-in and
    clock-out times, selfies and GPS locations."""
    worker = Worker.query.get_or_404(worker_id)

    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')
    query = WorkerAttendance.query.filter_by(worker_id=worker.id)

    df = dt = None
    if date_from:
        try:
            df = datetime.strptime(date_from, '%Y-%m-%d').date()
            query = query.filter(WorkerAttendance.date >= df)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to, '%Y-%m-%d').date()
            query = query.filter(WorkerAttendance.date <= dt)
        except ValueError:
            pass

    records = query.order_by(WorkerAttendance.date.desc()).all()

    # Summary stats over the shown range
    present_days = sum(1 for r in records if r.present)
    full_days = sum(1 for r in records if r.clock_in_at and r.clock_out_at)
    missing_out = sum(1 for r in records if r.clock_in_at and not r.clock_out_at)

    return render_template('attendance_worker.html',
                           worker=worker,
                           records=records,
                           present_days=present_days,
                           full_days=full_days,
                           missing_out=missing_out,
                           date_from=date_from or '',
                           date_to=date_to or '')


@app.route('/attendance/new', methods=['GET', 'POST'])
@login_required
@can_add_required
def new_attendance():
    """Record new attendance"""
    form = AttendanceForm()
    
    if form.validate_on_submit():
        # Check if attendance already exists for this worker on this date
        existing = WorkerAttendance.query.filter_by(
            worker_id=form.worker_id.data,
            date=form.date.data
        ).first()
        
        if existing:
            flash('Attendance already recorded for this worker on this date', 'warning')
            return render_template('attendance_form.html', form=form, title="Record Attendance")
        
        attendance = WorkerAttendance(
            worker_id=form.worker_id.data,
            date=form.date.data,
            present=form.present.data,
            check_in_time=form.check_in_time.data,
            check_out_time=form.check_out_time.data,
            overtime_hours=form.overtime_hours.data,
            pieces_completed=form.pieces_completed.data,
            deductions=form.deductions.data,
            deduction_reason=form.deduction_reason.data,
            bonus=form.bonus.data,
            bonus_reason=form.bonus_reason.data,
            notes=form.notes.data,
            created_by=current_user.id
        )
        
        try:
            db.session.add(attendance)
            db.session.commit()
            flash('Attendance recorded successfully', 'success')
            return redirect(url_for('attendance'))
        except Exception as e:
            db.session.rollback()
            flash('Error recording attendance', 'danger')
    
    return render_template('attendance_form.html', form=form, title="Record Attendance")


@app.route('/attendance/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_attendance(id):
    """Edit attendance record"""
    attendance = WorkerAttendance.query.get_or_404(id)
    form = AttendanceForm(obj=attendance)
    
    if form.validate_on_submit():
        attendance.worker_id = form.worker_id.data
        attendance.date = form.date.data
        attendance.present = form.present.data
        attendance.check_in_time = form.check_in_time.data
        attendance.check_out_time = form.check_out_time.data
        attendance.overtime_hours = form.overtime_hours.data
        attendance.pieces_completed = form.pieces_completed.data
        attendance.deductions = form.deductions.data
        attendance.deduction_reason = form.deduction_reason.data
        attendance.bonus = form.bonus.data
        attendance.bonus_reason = form.bonus_reason.data
        attendance.notes = form.notes.data
        
        try:
            db.session.commit()
            flash('Attendance updated successfully', 'success')
            return redirect(url_for('attendance'))
        except Exception as e:
            db.session.rollback()
            flash('Error updating attendance', 'danger')
    
    return render_template('attendance_form.html', form=form, attendance=attendance, title="Edit Attendance")


@app.route('/attendance/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_attendance(id):
    """Delete attendance record - Admin only"""
    attendance = WorkerAttendance.query.get_or_404(id)
    
    try:
        db.session.delete(attendance)
        db.session.commit()
        flash('Attendance record deleted successfully', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error deleting attendance record', 'danger')
    
    return redirect(url_for('attendance'))


@app.route('/advances', methods=['GET', 'POST'])
@login_required
@admin_required
def advances():
    """Overview of all salary advances across workers + record new one."""
    if request.method == 'POST':
        try:
            worker_id = int(request.form.get('worker_id') or 0)
            amount = float(request.form.get('amount') or 0)
        except (TypeError, ValueError):
            flash('Invalid worker or amount.', 'warning')
            return redirect(url_for('advances'))
        worker = Worker.query.get(worker_id)
        if not worker or amount <= 0:
            flash('Pick a worker and enter a positive amount.', 'warning')
            return redirect(url_for('advances'))

        date_str = request.form.get('date')
        try:
            adv_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.utcnow().date()
        except ValueError:
            adv_date = datetime.utcnow().date()

        adv = WorkerAdvance(
            worker_id=worker.id,
            amount=amount,
            date=adv_date,
            notes=(request.form.get('notes') or '').strip() or None,
            created_by=current_user.id
        )
        try:
            db.session.add(adv)
            db.session.commit()
            flash(f'Recorded advance of EGP {amount:,.0f} for {worker.name}.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {e}', 'danger')
        return redirect(url_for('advances'))

    status = request.args.get('status', 'all')
    q = (request.args.get('q') or '').strip()
    query = WorkerAdvance.query
    if status == 'outstanding':
        query = query.filter(WorkerAdvance.settled == False)
    elif status == 'settled':
        query = query.filter(WorkerAdvance.settled == True)
    advances_list = query.order_by(WorkerAdvance.date.desc(), WorkerAdvance.id.desc()).all()
    if q:
        ql = q.lower()
        advances_list = [a for a in advances_list if a.worker and ql in a.worker.name.lower()]

    workers = Worker.query.filter_by(is_active=True).order_by(Worker.name).all()

    total_outstanding = sum(a.amount for a in advances_list if not a.settled)
    total_settled = sum(a.amount for a in advances_list if a.settled)
    workers_with_outstanding = len({a.worker_id for a in advances_list if not a.settled})

    return render_template('advances.html',
                           advances_list=advances_list,
                           workers=workers,
                           status=status, q=q,
                           total_outstanding=total_outstanding,
                           total_settled=total_settled,
                           workers_with_outstanding=workers_with_outstanding)


@app.route('/workers/<int:id>/settle-payroll', methods=['POST'])
@login_required
@admin_required
def settle_payroll(id):
    """Close out the worker's account for a period — records the actual payout as an Expense."""
    worker = Worker.query.get_or_404(id)
    try:
        period_start = datetime.strptime(request.form.get('period_start'), '%Y-%m-%d').date()
        period_end = datetime.strptime(request.form.get('period_end'), '%Y-%m-%d').date()
        net_paid = float(request.form.get('net_paid') or 0)
        gross_salary = float(request.form.get('gross_salary') or 0)
        advances_deducted = float(request.form.get('advances_deducted') or 0)
        extra_deductions = float(request.form.get('extra_deductions') or 0)
        extra_bonus = float(request.form.get('extra_bonus') or 0)
    except (TypeError, ValueError) as e:
        flash(f'Invalid input: {e}', 'danger')
        return redirect(url_for('worker_report', id=id))

    if net_paid <= 0:
        flash('Net amount paid must be greater than zero.', 'warning')
        return redirect(url_for('worker_report', id=id))

    # Create the matching Expense entry — this is the cash actually leaving the business
    expense_brand = worker.assigned_brand if worker.assigned_brand in ('URBRAND', 'SURVACCI', 'AZIZ') else 'URBRAND'
    expense = Expense(
        name=f'Salary payment — {worker.name} ({period_start.strftime("%b %d")}–{period_end.strftime("%b %d, %Y")})',
        amount=net_paid,
        date=datetime.utcnow().date(),
        brand=expense_brand,
        notes=(request.form.get('notes') or '').strip() or None,
        created_by=current_user.id
    )
    db.session.add(expense)
    db.session.flush()

    payroll = WorkerPayroll(
        worker_id=worker.id,
        period_start=period_start,
        period_end=period_end,
        gross_salary=gross_salary,
        advances_deducted=advances_deducted,
        extra_deductions=extra_deductions,
        extra_bonus=extra_bonus,
        net_paid=net_paid,
        expense_id=expense.id,
        notes=(request.form.get('notes') or '').strip() or None,
        created_by=current_user.id
    )
    db.session.add(payroll)

    # Optionally mark unsettled advances dated within the period as settled
    if advances_deducted > 0:
        unsettled = [a for a in worker.advances if not a.settled and a.date and period_start <= a.date <= period_end]
        unsettled.sort(key=lambda a: a.date)
        remaining = advances_deducted
        for a in unsettled:
            if remaining <= 0: break
            if a.amount <= remaining + 0.01:
                a.settled = True
                a.settled_at = datetime.utcnow()
                remaining -= a.amount

    try:
        db.session.commit()
        flash(f'Settled EGP {net_paid:,.0f} for {worker.name}. Recorded as expense.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('worker_report', id=id))


@app.route('/payroll/<int:payroll_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_payroll(payroll_id):
    """Reverse a payroll settlement — also deletes the linked expense."""
    p = WorkerPayroll.query.get_or_404(payroll_id)
    wid = p.worker_id
    if p.expense_id:
        exp = Expense.query.get(p.expense_id)
        if exp: db.session.delete(exp)
    try:
        db.session.delete(p)
        db.session.commit()
        flash('Payroll settlement reversed (expense entry also removed).', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('worker_report', id=wid))


@app.route('/workers/<int:id>/advance', methods=['POST'])
@login_required
@admin_required
def record_advance(id):
    """Record a salary advance ('سلفة') for a worker."""
    worker = Worker.query.get_or_404(id)
    try:
        amount = float(request.form.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        flash('Enter a positive amount.', 'warning')
        return redirect(request.referrer or url_for('worker_report', id=id))

    date_str = request.form.get('date')
    try:
        adv_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.utcnow().date()
    except ValueError:
        adv_date = datetime.utcnow().date()
    notes = (request.form.get('notes') or '').strip() or None

    adv = WorkerAdvance(
        worker_id=worker.id,
        amount=amount,
        date=adv_date,
        notes=notes,
        created_by=current_user.id
    )
    try:
        db.session.add(adv)
        db.session.commit()
        flash(f'Recorded advance of EGP {amount:,.0f} for {worker.name}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('worker_report', id=id))


@app.route('/advances/<int:advance_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_advance(advance_id):
    adv = WorkerAdvance.query.get_or_404(advance_id)
    wid = adv.worker_id
    try:
        db.session.delete(adv)
        db.session.commit()
        flash('Advance deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('worker_report', id=wid))


@app.route('/advances/<int:advance_id>/settle', methods=['POST'])
@login_required
@admin_required
def settle_advance(advance_id):
    """Mark an advance as settled (already deducted from a payroll)."""
    adv = WorkerAdvance.query.get_or_404(advance_id)
    adv.settled = not adv.settled
    adv.settled_at = datetime.utcnow() if adv.settled else None
    try:
        db.session.commit()
        flash(f'Advance marked as {"settled" if adv.settled else "outstanding"}.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {e}', 'danger')
    return redirect(request.referrer or url_for('worker_report', id=adv.worker_id))


@app.route('/workers/<int:id>/report')
@login_required
@admin_required
def worker_report(id):
    """Generate detailed report for a specific worker"""
    worker = Worker.query.get_or_404(id)
    
    # Get date range (default to current month)
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')
    
    if not date_from or not date_to:
        today = datetime.utcnow().date()
        date_from = today.replace(day=1)
        date_to = today
    else:
        try:
            date_from = datetime.strptime(date_from, '%Y-%m-%d').date()
            date_to = datetime.strptime(date_to, '%Y-%m-%d').date()
        except ValueError:
            today = datetime.utcnow().date()
            date_from = today.replace(day=1)
            date_to = today
    
    # Get attendance records
    attendances = WorkerAttendance.query.filter(
        WorkerAttendance.worker_id == worker.id,
        WorkerAttendance.date >= date_from,
        WorkerAttendance.date <= date_to
    ).order_by(WorkerAttendance.date).all()
    
    # Calculate statistics
    total_days = len([a for a in attendances if a.present])
    total_salary = sum(a.calculate_daily_pay() for a in attendances)
    total_overtime = sum(a.overtime_hours for a in attendances)
    total_deductions = sum(a.deductions for a in attendances)
    total_bonuses = sum(a.bonus for a in attendances)
    
    stats = {
        'total_days': total_days,
        'total_salary': total_salary,
        'total_overtime': total_overtime,
        'total_deductions': total_deductions,
        'total_bonuses': total_bonuses,
        'net_salary': total_salary
    }

    # Advances in this period + all outstanding
    advances_in_period = [a for a in worker.advances if a.date and date_from <= a.date <= date_to]
    advances_total_period = sum(a.amount for a in advances_in_period)
    stats['advances_in_period'] = advances_total_period
    stats['outstanding_advances'] = worker.outstanding_advances
    stats['net_salary_after_advances'] = total_salary - advances_total_period

    return render_template('worker_report.html',
                         worker=worker,
                         attendances=attendances,
                         stats=stats,
                         date_from=date_from,
                         date_to=date_to,
                         advances_in_period=sorted(advances_in_period, key=lambda a: a.date or datetime.min.date(), reverse=True),
                         all_advances=sorted(list(worker.advances or []), key=lambda a: a.date or datetime.min.date(), reverse=True))


