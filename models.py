from app import db
from flask_login import UserMixin
from datetime import datetime, timedelta
from sqlalchemy import func
import json

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='worker')  # 'admin' | 'worker' | 'user'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def is_admin(self):
        return self.role == 'admin'

    def is_worker(self):
        return self.role == 'worker'

    def is_viewer(self):
        return self.role == 'user'

    def can_add(self):
        """Only admins can create/modify records or handle money. Workers and
        viewers are view-only (they can still clock in/out, which is separate)."""
        return self.role == 'admin'

class Client(db.Model):
    """Client database for managing customer information"""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    phone_number = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(120))
    address = db.Column(db.Text)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def __repr__(self):
        return f'<Client {self.name}>'

class ProductType(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    selling_price = db.Column(db.Float, default=0.0)
    cost_price = db.Column(db.Float, default=0.0)
    brand_group = db.Column(db.String(20), nullable=False, default='SHARED')  # 'SHARED' or 'AZIZ'
    available_colors = db.Column(db.Text, default='')  # Comma-separated list of colors
    available_sizes = db.Column(db.Text, default='')  # Comma-separated list of sizes
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relationships
    color_inventories = db.relationship('ColorSizeInventory', backref='product_type', lazy=True, cascade='all, delete-orphan')
    
    def get_colors_list(self):
        """Get list of available colors"""
        return [color.strip() for color in self.available_colors.split(',') if color.strip()]
    
    def get_sizes_list(self):
        """Get list of available sizes"""
        return [size.strip() for size in self.available_sizes.split(',') if size.strip()]

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_code = db.Column(db.String(50), unique=True, nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey('client.id'), nullable=True)  # Optional for backward compatibility
    client_name = db.Column(db.String(200), nullable=False)  # Keep for backward compatibility
    phone_number = db.Column(db.String(20), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow().date())
    total_pieces = db.Column(db.Integer, nullable=False, default=0)
    is_printed = db.Column(db.Boolean, default=False)
    paid_amount = db.Column(db.Float, default=0.0)
    remaining_amount = db.Column(db.Float, default=0.0)
    brand = db.Column(db.String(50), nullable=False)  # URBRAND or SURVACCI
    notes = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    delivered = db.Column(db.Boolean, default=False)
    delivered_at = db.Column(db.DateTime, nullable=True)
    delivered_pieces = db.Column(db.Integer, default=0, nullable=False)

    creator = db.relationship('User', foreign_keys=[created_by], backref='orders_created')

    @property
    def pieces_remaining_to_deliver(self):
        return max(0, (self.total_pieces or 0) - (self.delivered_pieces or 0))

    @property
    def payment_status(self):
        """Returns 'unpaid' | 'deposit' | 'paid'."""
        if (self.paid_amount or 0) <= 0:
            return 'unpaid'
        if (self.remaining_amount or 0) <= 0.01:
            return 'paid'
        return 'deposit'
    
    # Relationships
    client = db.relationship('Client', backref='orders', lazy=True)
    order_items = db.relationship('OrderItem', backref='order', lazy=True, cascade='all, delete-orphan')
    
    # Legacy properties for backward compatibility
    @property
    def product_type_obj(self):
        if self.order_items:
            return self.order_items[0].product_type
        return None
    
    @staticmethod
    def generate_order_code():
        """Generate unique order code"""
        import random
        import string
        while True:
            code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
            if not Order.query.filter_by(order_code=code).first():
                return code
    
    @property
    def total_amount(self):
        """Calculate total amount based on order items"""
        return sum(item.total_price for item in self.order_items)

    @property
    def profit(self):
        """Calculate profit for this order"""
        return sum(item.profit for item in self.order_items)

    @property
    def cost(self):
        """Calculate total cost for this order"""
        return sum(item.total_cost for item in self.order_items)

    @property
    def returned_quantity(self):
        """Total pieces returned across all items in this order"""
        return sum(r.quantity for r in self.returns)

    @property
    def returned_amount(self):
        """Total monetary value returned"""
        return sum(r.amount_refunded for r in self.returns)

    @property
    def net_amount(self):
        """Total amount minus returns"""
        return self.total_amount - self.returned_amount

    @property
    def net_pieces(self):
        """Total pieces minus returned pieces"""
        return (self.total_pieces or 0) - self.returned_quantity

    @property
    def revenue(self):
        """Calculate revenue for this order, net of returns"""
        return self.net_amount
    
    @property
    def number_of_colors(self):
        """Calculate number of different colors in this order"""
        colors = set()
        for item in self.order_items:
            if item.is_custom_product:
                if item.custom_color_size_matrix:
                    try:
                        matrix = json.loads(item.custom_color_size_matrix)
                        colors.update(matrix.keys())
                    except:
                        pass
                elif item.custom_product_color:
                    colors.add(item.custom_product_color)
            else:
                breakdown = item.get_color_size_breakdown()
                colors.update(breakdown.keys())
        return len(colors)
    
    @property
    def pieces_per_color(self):
        """Calculate average pieces per color"""
        num_colors = self.number_of_colors
        return round(self.total_pieces / num_colors) if num_colors > 0 else 0

class OrderItem(db.Model):
    """Individual product items within an order"""
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=True)  # Made nullable for custom products
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    color_size_breakdown = db.Column(db.Text, default='{}')  # JSON string storing color/size breakdown
    
    # Custom product fields (when product_type_id is null)
    is_custom_product = db.Column(db.Boolean, default=False)
    custom_product_name = db.Column(db.String(200), nullable=True)
    custom_product_description = db.Column(db.Text, nullable=True)
    custom_product_color = db.Column(db.String(50), nullable=True)
    custom_product_size = db.Column(db.String(20), nullable=True)
    custom_color_size_matrix = db.Column(db.Text, nullable=True)  # JSON string for custom color/size breakdown
    
    # Relationships
    product_type = db.relationship('ProductType', backref='order_items')
    
    @property
    def total_price(self):
        """Calculate total price for this item"""
        return self.quantity * self.unit_price

    @property
    def returned_quantity(self):
        """Total quantity returned for this specific item"""
        return sum(r.quantity for r in self.returns)

    @property
    def net_quantity(self):
        """Quantity minus returns"""
        return self.quantity - self.returned_quantity
    
    @property
    def total_cost(self):
        """Calculate total cost for this item"""
        if self.is_custom_product:
            # For custom products, assume cost is 50% of selling price (or you can add a custom_cost_price field)
            return self.quantity * (self.unit_price * 0.5)
        return self.quantity * self.product_type.cost_price
    
    @property
    def profit(self):
        """Calculate profit for this item"""
        return self.total_price - self.total_cost
    
    def get_color_size_breakdown(self):
        """Get color/size breakdown as dictionary"""
        try:
            if self.is_custom_product and self.custom_color_size_matrix:
                return json.loads(self.custom_color_size_matrix)
            elif self.color_size_breakdown:
                return json.loads(self.color_size_breakdown)
            return {}
        except:
            return {}
    
    def set_color_size_breakdown(self, breakdown_dict):
        """Set color/size breakdown from dictionary"""
        self.color_size_breakdown = json.dumps(breakdown_dict)
    
    @property
    def product_name(self):
        """Get product name (either from ProductType or custom name)"""
        if self.is_custom_product:
            return self.custom_product_name
        return self.product_type.name if self.product_type else "Unknown Product"
    
    @property
    def product_description(self):
        """Get full product description including color/size"""
        if self.is_custom_product:
            desc = self.custom_product_name
            
            # If we have a color-size matrix, show breakdown
            if self.custom_color_size_matrix:
                try:
                    matrix = json.loads(self.custom_color_size_matrix)
                    if matrix:
                        breakdown_parts = []
                        for color, sizes in matrix.items():
                            size_parts = [f"{size}: {qty}" for size, qty in sizes.items() if qty > 0]
                            if size_parts:
                                breakdown_parts.append(f"{color} ({', '.join(size_parts)})")
                        
                        if breakdown_parts:
                            desc += f" - {' | '.join(breakdown_parts)}"
                except:
                    pass
            else:
                # Fallback to single color/size if no matrix
                if self.custom_product_color:
                    desc += f" - {self.custom_product_color}"
                if self.custom_product_size:
                    desc += f" ({self.custom_product_size})"
            
            if self.custom_product_description:
                desc += f" - {self.custom_product_description}"
            return desc
        else:
            return self.product_type.name if self.product_type else "Unknown Product"

class ColorSizeInventory(db.Model):
    """Detailed inventory tracking by color and size"""
    id = db.Column(db.Integer, primary_key=True)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=False)
    storage_type = db.Column(db.String(20), nullable=False)  # 'SHARED' or 'AZIZ'
    color = db.Column(db.String(50), nullable=False)
    size = db.Column(db.String(20), nullable=True)  # Optional for size tracking
    quantity = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Composite unique constraint
    __table_args__ = (db.UniqueConstraint('product_type_id', 'storage_type', 'color', 'size', name='unique_product_color_size'),)
    
    @staticmethod
    def get_inventory_for_product(product_type_id, storage_type):
        """Get all inventory records for a product"""
        return ColorSizeInventory.query.filter_by(
            product_type_id=product_type_id,
            storage_type=storage_type
        ).all()
    
    @staticmethod
    def update_inventory(product_type_id, storage_type, color, size, quantity_change):
        """Update inventory for specific color/size combination"""
        inventory = ColorSizeInventory.query.filter_by(
            product_type_id=product_type_id,
            storage_type=storage_type,
            color=color,
            size=size
        ).first()
        
        if not inventory:
            inventory = ColorSizeInventory(
                product_type_id=product_type_id,
                storage_type=storage_type,
                color=color,
                size=size,
                quantity=max(0, quantity_change)
            )
            db.session.add(inventory)
        else:
            inventory.quantity = max(0, inventory.quantity + quantity_change)
            inventory.updated_at = datetime.utcnow()
        
        return inventory

class Inventory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=False)
    storage_type = db.Column(db.String(20), nullable=False)  # 'SHARED' or 'AZIZ'
    quantity = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Composite unique constraint to ensure one record per product per storage type
    __table_args__ = (db.UniqueConstraint('product_type_id', 'storage_type', name='unique_product_storage'),)
    
    @staticmethod
    def get_available_stock(product_type_id, brand):
        """Get available stock for a product based on brand"""
        from models import ProductType
        
        # Get the product to check its brand group
        product = ProductType.query.get(product_type_id)
        if not product:
            return 0
        
        # Use the product's assigned brand group for storage type
        storage_type = product.brand_group
        
        inventory = Inventory.query.filter_by(
            product_type_id=product_type_id,
            storage_type=storage_type
        ).first()
        
        return inventory.quantity if inventory else 0
    
    @staticmethod
    def update_stock(product_type_id, brand, quantity_used):
        """Update stock when an order is placed"""
        from models import ProductType
        
        # Get the product to check its brand group
        product = ProductType.query.get(product_type_id)
        if not product:
            return False
        
        # Use the product's assigned brand group for storage type
        storage_type = product.brand_group
            
        inventory = Inventory.query.filter_by(
            product_type_id=product_type_id,
            storage_type=storage_type
        ).first()
        
        if not inventory:
            # Create inventory record if it doesn't exist
            inventory = Inventory(
                product_type_id=product_type_id,
                storage_type=storage_type,
                quantity=0
            )
            db.session.add(inventory)
        
        # Check if enough stock is available
        if inventory.quantity >= quantity_used:
            inventory.quantity -= quantity_used
            inventory.updated_at = datetime.utcnow()
            db.session.commit()
            return True
        else:
            return False
    
    @staticmethod
    def add_stock(product_type_id, storage_type, quantity):
        """Add stock to inventory"""
        inventory = Inventory.query.filter_by(
            product_type_id=product_type_id,
            storage_type=storage_type
        ).first()
        
        if not inventory:
            inventory = Inventory(
                product_type_id=product_type_id,
                storage_type=storage_type,
                quantity=quantity
            )
            db.session.add(inventory)
        else:
            inventory.quantity += quantity
            inventory.updated_at = datetime.utcnow()
        
        db.session.commit()
        return inventory

class StockMovement(db.Model):
    """Track all stock movements for audit purposes"""
    id = db.Column(db.Integer, primary_key=True)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=False)
    storage_type = db.Column(db.String(20), nullable=False)
    movement_type = db.Column(db.String(20), nullable=False)  # 'ADD', 'REMOVE', 'ORDER'
    quantity = db.Column(db.Integer, nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=True)
    notes = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    
    # Relationships
    product_type = db.relationship('ProductType', backref='stock_movements')
    order = db.relationship('Order', backref='stock_movements')
    user = db.relationship('User', backref='stock_movements')

class Expense(db.Model):
    """Track expenses for each brand"""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow().date())
    brand = db.Column(db.String(50), nullable=False)  # URBRAND, SURVACCI, or AZIZ
    notes = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    
    user = db.relationship('User', backref='expenses')

class Worker(db.Model):
    """Track workers/employees"""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    phone_number = db.Column(db.String(20))
    daily_salary = db.Column(db.Float, nullable=False, default=0.0)
    overtime_rate = db.Column(db.Float, default=0.0)  # per hour
    
    # Department and Brand Assignment
    department = db.Column(db.String(100), default='General')  # Print, Sewing, Packaging, etc.
    assigned_brand = db.Column(db.String(50), default='SHARED')  # URBRAND, SURVACCI, AZIZ, or SHARED
    
    # Enhanced Piece-rate payment system with multiple tiers
    piece_rate_enabled = db.Column(db.Boolean, default=False)
    
    # Tier 1: Base pieces (0 to tier1_threshold)
    tier1_threshold = db.Column(db.Integer, default=1000)  # pieces in tier 1
    tier1_rate = db.Column(db.Float, default=3.0)  # rate per piece for tier 1
    
    # Tier 2: Second threshold (tier1_threshold+1 to tier2_threshold)
    tier2_threshold = db.Column(db.Integer, default=1500)  # pieces at end of tier 2
    tier2_rate = db.Column(db.Float, default=2.0)  # rate per piece for tier 2
    
    # Tier 3: Third threshold (tier2_threshold+1 to tier3_threshold)
    tier3_threshold = db.Column(db.Integer, default=2000)  # pieces at end of tier 3
    tier3_rate = db.Column(db.Float, default=3.0)  # rate per piece for tier 3
    
    # Tier 4+: Beyond tier3_threshold
    tier4_rate = db.Column(db.Float, default=3.5)  # rate per piece beyond tier 3
    
    position = db.Column(db.String(100), default='Worker')
    hire_date = db.Column(db.Date, nullable=False, default=datetime.utcnow().date())
    is_active = db.Column(db.Boolean, default=True)
    notes = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    linked_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, unique=True)

    # Relationships
    user = db.relationship('User', foreign_keys=[created_by], backref='workers')
    linked_user = db.relationship('User', foreign_keys=[linked_user_id], backref=db.backref('linked_worker', uselist=False))
    attendances = db.relationship('WorkerAttendance', backref='worker', lazy=True, cascade='all, delete-orphan')
    
    def __repr__(self):
        return f'<Worker {self.name}>'
    
    def total_salary_for_period(self, start_date, end_date):
        """Calculate total salary for a date range"""
        attendances = WorkerAttendance.query.filter(
            WorkerAttendance.worker_id == self.id,
            WorkerAttendance.date >= start_date,
            WorkerAttendance.date <= end_date
        ).all()
        
        total = 0
        for attendance in attendances:
            total += attendance.calculate_daily_pay()
        
        return total
    
    @property
    def total_settled_salary(self):
        """Total payroll actually paid to this worker (lifetime)."""
        return sum(p.net_paid for p in (self.payrolls or []))

    def settled_salary_for_period(self, start_date, end_date):
        """Payrolls whose period START falls within the window — counted as cash out for that month."""
        return sum(p.net_paid for p in (self.payrolls or [])
                   if p.created_at and start_date <= p.created_at.date() <= end_date)

    def accrued_salary_for_period(self, start_date, end_date):
        """Work done × rate within the window (whether paid or not)."""
        return self.total_salary_for_period(start_date, end_date)

    @property
    def outstanding_payroll(self):
        """Lifetime work done minus what's been paid (still owed to the worker)."""
        # Sum all attendance ever
        try:
            from datetime import date as _date
            total_accrued = sum(a.calculate_daily_pay() for a in (self.attendances or []) if a.present)
        except Exception:
            total_accrued = 0
        return max(0, total_accrued - self.total_settled_salary)

    @property
    def outstanding_advances(self):
        """Total unsettled advances owed by this worker."""
        return sum(a.amount for a in (self.advances or []) if not a.settled)

    def advances_total_for_period(self, start_date, end_date):
        """Sum of advances dated within [start_date, end_date] (settled or not)."""
        return sum(a.amount for a in (self.advances or []) if a.date and start_date <= a.date <= end_date)

    def days_worked_this_month(self):
        """Count days worked in current month"""
        today = datetime.utcnow().date()
        start_of_month = today.replace(day=1)
        
        return WorkerAttendance.query.filter(
            WorkerAttendance.worker_id == self.id,
            WorkerAttendance.date >= start_of_month,
            WorkerAttendance.date <= today,
            WorkerAttendance.present == True
        ).count()


class WorkerAttendance(db.Model):
    """Daily attendance tracking for workers"""
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey('worker.id'), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow().date())
    present = db.Column(db.Boolean, default=False)
    check_in_time = db.Column(db.Time)
    check_out_time = db.Column(db.Time)
    overtime_hours = db.Column(db.Float, default=0.0)
    pieces_completed = db.Column(db.Integer, default=0)  # pieces completed that day
    deductions = db.Column(db.Float, default=0.0)
    deduction_reason = db.Column(db.String(500), default='')
    bonus = db.Column(db.Float, default=0.0)
    bonus_reason = db.Column(db.String(500), default='')
    notes = db.Column(db.Text, default='')
    photo = db.Column(db.Text)                              # base64 JPEG of selfie at clock-in
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    location_accuracy = db.Column(db.Float)                 # GPS accuracy (metres) at clock-in
    clock_in_at = db.Column(db.DateTime)                    # exact UTC timestamp of selfie clock-in
    # --- Clock-out (when the worker leaves) ---
    photo_out = db.Column(db.Text)                          # base64 JPEG of selfie at clock-out
    latitude_out = db.Column(db.Float)
    longitude_out = db.Column(db.Float)
    location_accuracy_out = db.Column(db.Float)             # GPS accuracy (metres) at clock-out
    clock_out_at = db.Column(db.DateTime)                   # exact UTC timestamp of selfie clock-out
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    # Unique constraint to prevent duplicate entries for same worker on same date
    __table_args__ = (db.UniqueConstraint('worker_id', 'date', name='unique_worker_date'),)
    
    # Relationships
    user = db.relationship('User', backref='worker_attendances')
    
    def __repr__(self):
        return f'<WorkerAttendance {self.worker.name} - {self.date}>'

    @property
    def is_clocked_in(self):
        return self.clock_in_at is not None

    @property
    def is_clocked_out(self):
        return self.clock_out_at is not None

    @property
    def worked_duration(self):
        """timedelta between clock-in and clock-out, else None."""
        if self.clock_in_at and self.clock_out_at:
            delta = self.clock_out_at - self.clock_in_at
            if delta.total_seconds() < 0:
                delta += timedelta(days=1)
            return delta
        return None

    @property
    def worked_duration_str(self):
        """Human 'Xh Ym' between clock-in and clock-out, or '—'."""
        d = self.worked_duration
        if not d:
            return '—'
        total_min = int(d.total_seconds() // 60)
        return f'{total_min // 60}h {total_min % 60}m'

    def calculate_regular_hours(self):
        """Calculate regular working hours (8 hours standard)"""
        if not self.present or not self.check_in_time or not self.check_out_time:
            return 0
        
        # Convert times to datetime objects for calculation
        check_in = datetime.combine(self.date, self.check_in_time)
        check_out = datetime.combine(self.date, self.check_out_time)
        
        # Handle overnight shifts
        if check_out < check_in:
            check_out += timedelta(days=1)
        
        total_hours = (check_out - check_in).total_seconds() / 3600
        regular_hours = min(total_hours, 8)  # Max 8 regular hours
        
        return round(regular_hours, 2)
    
    def calculate_overtime_hours_auto(self):
        """Auto-calculate overtime based on check-in/out times"""
        if not self.present or not self.check_in_time or not self.check_out_time:
            return 0
        
        # Convert times to datetime objects for calculation
        check_in = datetime.combine(self.date, self.check_in_time)
        check_out = datetime.combine(self.date, self.check_out_time)
        
        # Handle overnight shifts
        if check_out < check_in:
            check_out += timedelta(days=1)
        
        total_hours = (check_out - check_in).total_seconds() / 3600
        overtime_hours = max(0, total_hours - 8)  # Overtime after 8 hours
        
        return round(overtime_hours, 2)
    
    def calculate_piece_rate_pay(self):
        """Calculate piece-rate pay based on completed pieces and multi-tier thresholds"""
        if not self.present or not self.worker.piece_rate_enabled or self.pieces_completed <= 0:
            return 0.0
        
        total_piece_pay = 0.0
        pieces_remaining = self.pieces_completed
        
        # Tier 1: 1 to tier1_threshold (e.g., 1-1000 pieces at 3 EGP each)
        if pieces_remaining > 0:
            tier1_pieces = min(pieces_remaining, self.worker.tier1_threshold)
            total_piece_pay += tier1_pieces * self.worker.tier1_rate
            pieces_remaining -= tier1_pieces
        
        # Tier 2: tier1_threshold+1 to tier2_threshold (e.g., 1001-1500 pieces at 2 EGP each)
        if pieces_remaining > 0:
            tier2_pieces = min(pieces_remaining, self.worker.tier2_threshold - self.worker.tier1_threshold)
            total_piece_pay += tier2_pieces * self.worker.tier2_rate
            pieces_remaining -= tier2_pieces
        
        # Tier 3: tier2_threshold+1 to tier3_threshold (e.g., 1501-2000 pieces at 3 EGP each)
        if pieces_remaining > 0:
            tier3_pieces = min(pieces_remaining, self.worker.tier3_threshold - self.worker.tier2_threshold)
            total_piece_pay += tier3_pieces * self.worker.tier3_rate
            pieces_remaining -= tier3_pieces
        
        # Tier 4+: Beyond tier3_threshold (e.g., 2001+ pieces at 3.5 EGP each)
        if pieces_remaining > 0:
            total_piece_pay += pieces_remaining * self.worker.tier4_rate
        
        return round(total_piece_pay, 2)

    def calculate_daily_pay(self):
        """Calculate total daily pay including salary, overtime, piece-rate, deductions, and bonuses"""
        if not self.present:
            return 0
        
        total_pay = 0.0
        
        # Add base daily salary (if not piece-rate only)
        if not self.worker.piece_rate_enabled:
            total_pay += self.worker.daily_salary
        
        # Add piece-rate pay if enabled
        if self.worker.piece_rate_enabled:
            total_pay += self.calculate_piece_rate_pay()
        
        # Add overtime pay
        overtime_pay = self.overtime_hours * self.worker.overtime_rate
        total_pay += overtime_pay
        
        # Add bonuses and subtract deductions
        total_pay += self.bonus - self.deductions
        
        return round(max(0, total_pay), 2)  # Ensure no negative pay


# Add inventory relationships after all models are defined
ProductType.inventory_items = db.relationship('Inventory', backref='product_type_obj', lazy=True)

class MoneyTransfer(db.Model):
    __tablename__ = 'money_transfer'

    id = db.Column(db.Integer, primary_key=True)
    sender_name = db.Column(db.String(200), nullable=False)
    sender_phone = db.Column(db.String(20))
    amount = db.Column(db.Float, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    creator = db.relationship('User', foreign_keys=[created_by], backref='transfers_created')

    def __repr__(self):
        return f'<MoneyTransfer {self.sender_name}: EGP {self.amount}>'


class Distributor(db.Model):
    """A supplier/distributor — used to record where you take materials on credit from."""
    __tablename__ = 'distributor'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False, unique=True)
    location = db.Column(db.String(300))
    phone = db.Column(db.String(50))
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    user = db.relationship('User', backref='distributors_created')

    @property
    def total_borrowed(self):
        return sum(d.total_amount for d in (self.debts or []))

    @property
    def total_paid_to(self):
        return sum(d.total_paid for d in (self.debts or []))

    @property
    def total_outstanding(self):
        return sum(d.outstanding for d in (self.debts or []))

    @property
    def open_debts_count(self):
        return sum(1 for d in (self.debts or []) if d.outstanding > 0)


class SupplierDebt(db.Model):
    """Fabric / materials taken from a supplier on credit. NOT an expense until paid."""
    __tablename__ = 'supplier_debt'

    id = db.Column(db.Integer, primary_key=True)
    distributor_id = db.Column(db.Integer, db.ForeignKey('distributor.id'), nullable=True)
    supplier_name = db.Column(db.String(200), nullable=False)   # kept for backward compat; auto-set from distributor
    description = db.Column(db.Text)                          # what was taken (e.g. "100 kg cotton 180gsm")
    total_amount = db.Column(db.Float, nullable=False)
    brand = db.Column(db.String(50))                          # optional URBRAND/SURVACCI/AZIZ/SHARED
    date_taken = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    user = db.relationship('User', backref='supplier_debts')
    distributor = db.relationship('Distributor', backref=db.backref('debts', lazy=True))

    @property
    def total_paid(self):
        return sum(p.amount for p in (self.payments or []))

    @property
    def outstanding(self):
        return max(0.0, (self.total_amount or 0) - self.total_paid)

    @property
    def status(self):
        if self.total_paid <= 0: return 'outstanding'
        if self.outstanding <= 0.01: return 'paid'
        return 'partial'


class SupplierPayment(db.Model):
    """A payment made against a SupplierDebt. Auto-creates a matching Expense row."""
    __tablename__ = 'supplier_payment'

    id = db.Column(db.Integer, primary_key=True)
    debt_id = db.Column(db.Integer, db.ForeignKey('supplier_debt.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date_paid = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    method = db.Column(db.String(50))                          # e.g. 'cash', 'bank transfer'
    notes = db.Column(db.Text)
    expense_id = db.Column(db.Integer, db.ForeignKey('expense.id'), nullable=True)  # auto-linked expense
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    debt = db.relationship('SupplierDebt', backref=db.backref('payments', cascade='all, delete-orphan', lazy=True))
    expense = db.relationship('Expense', foreign_keys=[expense_id])
    user = db.relationship('User', backref='supplier_payments')


class StockAudit(db.Model):
    """A periodic physical stock count ('الجرد'). Compares system inventory vs real-world count."""
    __tablename__ = 'stock_audit'

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    title = db.Column(db.String(200))                 # e.g. "Weekly audit — May 14"
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    user = db.relationship('User', backref='stock_audits')

    @property
    def total_discrepancy_pieces(self):
        """Sum of absolute differences across all audited cells."""
        return sum(abs(it.discrepancy) for it in (self.items or []))

    @property
    def total_short_pieces(self):
        """Cells where physical count was LESS than system (missing stock)."""
        return sum(it.discrepancy for it in (self.items or []) if it.discrepancy > 0)

    @property
    def total_over_pieces(self):
        """Cells where physical count exceeded system (extra found)."""
        return sum(-it.discrepancy for it in (self.items or []) if it.discrepancy < 0)


class StockAuditItem(db.Model):
    """One row per (product, color, size) in a stock audit."""
    __tablename__ = 'stock_audit_item'

    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey('stock_audit.id'), nullable=False)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=False)
    storage_type = db.Column(db.String(50))
    color = db.Column(db.String(50))
    size = db.Column(db.String(20))
    system_quantity = db.Column(db.Integer, nullable=False, default=0)
    real_quantity = db.Column(db.Integer, nullable=False, default=0)
    discrepancy = db.Column(db.Integer, nullable=False, default=0)   # system − real (positive = missing)
    notes = db.Column(db.Text)

    audit = db.relationship('StockAudit', backref=db.backref('items', cascade='all, delete-orphan', lazy=True))
    product_type = db.relationship('ProductType')


class WorkerPayroll(db.Model):
    """A salary settlement event — when admin actually pays a worker for a period.

    Until a payroll record exists for a period, salary is only 'accrued' (work done)
    and does NOT count as an expense. Only the actual payment counts.
    """
    __tablename__ = 'worker_payroll'

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey('worker.id'), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    gross_salary = db.Column(db.Float, nullable=False, default=0.0)       # work × rate + bonuses
    advances_deducted = db.Column(db.Float, nullable=False, default=0.0)
    extra_deductions = db.Column(db.Float, nullable=False, default=0.0)   # admin manual deductions
    extra_bonus = db.Column(db.Float, nullable=False, default=0.0)        # admin manual bonus
    net_paid = db.Column(db.Float, nullable=False)                        # actual cash handed over
    expense_id = db.Column(db.Integer, db.ForeignKey('expense.id'), nullable=True)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    worker = db.relationship('Worker', backref=db.backref('payrolls', cascade='all, delete-orphan', lazy=True))
    expense = db.relationship('Expense', foreign_keys=[expense_id])
    user = db.relationship('User', backref='worker_payrolls')


class WorkerAdvance(db.Model):
    """A salary advance ('سلفة') given to a worker — deducted from their next payroll."""
    __tablename__ = 'worker_advance'

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey('worker.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    notes = db.Column(db.Text)
    settled = db.Column(db.Boolean, default=False, nullable=False)  # mark when deducted from payroll
    settled_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    worker = db.relationship('Worker', backref=db.backref('advances', cascade='all, delete-orphan', lazy=True))
    user = db.relationship('User', backref='worker_advances')


class OrderDelivery(db.Model):
    """Audit trail of every pickup event for an order — supports partial deliveries."""
    __tablename__ = 'order_delivery'

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    pieces = db.Column(db.Integer, nullable=False, default=0)
    payment_received = db.Column(db.Float, default=0.0, nullable=False)
    action = db.Column(db.String(40))           # 'partial' | 'full_paid' | 'full_deposit' | 'full_owes'
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    order = db.relationship('Order', backref=db.backref('deliveries', cascade='all, delete-orphan', lazy=True))
    user = db.relationship('User', backref='delivery_events')


class FactoryYieldRule(db.Model):
    """Standard 'pieces per kilo' rates for product types — used by the factory calculator."""
    __tablename__ = 'factory_yield_rule'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False, unique=True)   # e.g. "Round neck T-shirt"
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=True)
    pieces_per_kilo = db.Column(db.Float, nullable=False)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    user = db.relationship('User', backref='factory_yield_rules')
    product_type = db.relationship('ProductType', backref='yield_rules')

    def __repr__(self):
        return f'<FactoryYieldRule {self.name} = {self.pieces_per_kilo}/kg>'


class FactoryCalculation(db.Model):
    """Snapshot of a factory production batch — kg in vs pieces out, with cost analysis."""
    __tablename__ = 'factory_calculation'

    id = db.Column(db.Integer, primary_key=True)
    label = db.Column(db.String(200))                 # optional name e.g. "March batch — black tees"
    brand = db.Column(db.String(50))                  # URBRAND/SURVACCI/AZIZ/None
    yield_rule_id = db.Column(db.Integer, db.ForeignKey('factory_yield_rule.id'), nullable=True)
    pieces_per_kilo_used = db.Column(db.Float)        # snapshot of rule at time of calc
    kilograms_sent = db.Column(db.Float, nullable=False)
    expected_pieces = db.Column(db.Integer, nullable=False)
    actual_pieces = db.Column(db.Integer, nullable=True)   # filled when batch is received
    total_cost = db.Column(db.Float, nullable=True)        # filled when batch is received
    status = db.Column(db.String(20), default='pending', nullable=False)  # pending | received
    received_at = db.Column(db.DateTime, nullable=True)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    user = db.relationship('User', backref='factory_calculations')
    yield_rule = db.relationship('FactoryYieldRule', backref='calculations')

    @property
    def receipts_count(self):
        return len(self.receipts) if self.receipts else 0

    @property
    def defective_pieces(self):
        return sum(d.pieces for d in (self.defects or []))

    @property
    def good_pieces(self):
        if self.actual_pieces is None: return 0
        return max(0, self.actual_pieces - self.defective_pieces)

    @property
    def cost_per_good_piece(self):
        if not self.total_cost or not self.good_pieces: return 0.0
        return self.total_cost / self.good_pieces

    @property
    def defect_loss_value(self):
        """Money 'lost' to defects, valued at the cost-per-piece rate."""
        if not self.total_cost or not self.actual_pieces: return 0.0
        return self.defective_pieces * (self.total_cost / self.actual_pieces)

    @property
    def is_pending(self):
        return self.status != 'received' or self.actual_pieces is None

    @property
    def pieces_missing(self):
        if self.actual_pieces is None: return 0
        return max(0, self.expected_pieces - self.actual_pieces)

    @property
    def yield_percent(self):
        if not self.expected_pieces or self.actual_pieces is None: return 0.0
        return (self.actual_pieces / self.expected_pieces * 100.0)

    @property
    def expected_cost_per_piece(self):
        if not self.total_cost or not self.expected_pieces: return 0.0
        return (self.total_cost / self.expected_pieces)

    @property
    def actual_cost_per_piece(self):
        if not self.total_cost or not self.actual_pieces: return 0.0
        return (self.total_cost / self.actual_pieces)

    @property
    def variance_per_piece(self):
        return self.actual_cost_per_piece - self.expected_cost_per_piece

    @property
    def kg_per_piece(self):
        if not self.actual_pieces: return 0.0
        return (self.kilograms_sent / self.actual_pieces)

    @property
    def cost_of_missing_pieces(self):
        return self.pieces_missing * self.expected_cost_per_piece

    @property
    def total_fabric_rolls(self):
        """Total count of fabric bolts ('توب قماش') sent with this batch."""
        return sum(fr.quantity for fr in (self.fabric_rolls or []))

    @property
    def total_fabric_weight_kg(self):
        """Total weight of all fabric rolls sent with this batch (kg)."""
        return sum((fr.weight_kg or 0) for fr in (self.fabric_rolls or []))

    @property
    def fabric_rolls_summary(self):
        """Human summary like '10 Black, 2 White, 3 Green'."""
        return ', '.join(f'{fr.quantity} {fr.color}' for fr in (self.fabric_rolls or []))

    @property
    def products_served(self):
        """Distinct product names this batch carries fabric for (a batch can
        serve multiple products — e.g. t-shirts and pants)."""
        seen = []
        for fr in (self.fabric_rolls or []):
            name = fr.product_label
            if name and name not in seen:
                seen.append(name)
        return seen

    @property
    def fabric_rolls_by_product(self):
        """Fabric rolls grouped by product: {product_label: [rolls...]}."""
        grouped = {}
        for fr in (self.fabric_rolls or []):
            grouped.setdefault(fr.product_label, []).append(fr)
        return grouped

    @property
    def receive_products(self):
        """Distinct products in this batch, used to build the receive form.

        Each entry: {'pid', 'name', 'colors', 'sizes', 'is_catalog'}. Catalog
        products (linked to a ProductType) carry the colours/sizes needed to log
        a colour×size receipt that posts straight to storage; colours are the
        product's catalogue colours unioned with whatever colours were actually
        sent on this batch's rolls. Free-typed products have no catalogue link,
        so their pieces are counted but cannot be posted to colour/size storage."""
        out = []
        seen_pids = set()
        seen_names = set()
        rolls = list(self.fabric_rolls or [])
        for fr in rolls:
            pt = fr.product_type
            if pt:
                if pt.id in seen_pids:
                    continue
                seen_pids.add(pt.id)
                colors = list(pt.get_colors_list())
                for r in rolls:
                    if r.product_type_id == pt.id and r.color and r.color not in colors:
                        colors.append(r.color)
                out.append({
                    'pid': pt.id,
                    'name': pt.name,
                    'colors': colors,
                    'sizes': list(pt.get_sizes_list()),
                    'is_catalog': True,
                })
            else:
                key = (fr.product_name or '').strip().lower()
                if not key or key in seen_names:
                    continue
                seen_names.add(key)
                out.append({
                    'pid': None,
                    'name': fr.product_name,
                    'colors': [],
                    'sizes': [],
                    'is_catalog': False,
                })
        return out

    def __repr__(self):
        return f'<FactoryCalculation {self.id} {self.kilograms_sent}kg → {self.actual_pieces}pcs>'


## Fabric colour → swatch hex (kept in sync with the colour picker in factory_calculator.html)
FABRIC_COLOR_HEX = {
    'black': '#1a1a1a', 'white': '#ffffff', 'off white': '#f4f1ea', 'cream': '#fff4d6',
    'beige': '#e3d5b8', 'grey': '#9aa0a6', 'dark grey': '#4b4f54', 'navy': '#1f2a52',
    'royal blue': '#1565c0', 'light blue': '#7ec8e3', 'petrol': '#1b6b73', 'teal': '#00897b',
    'green': '#2e7d32', 'olive': '#808000', 'mustard': '#d3a625', 'yellow': '#f4c20d',
    'orange': '#e8650e', 'red': '#d32f2f', 'burgundy': '#7b1730', 'maroon': '#4a0e1f',
    'pink': '#e8669e', 'baby pink': '#f4c2c2', 'purple': '#6a1b9a', 'lilac': '#c8a2c8',
    'brown': '#6b4423', 'khaki': '#bdb76b',
}


class FactoryFabricRoll(db.Model):
    """A type of fabric bolt/roll ('توب قماش') sent with a factory batch — one row per
    (product, colour), holding how many bolts of that colour were sent.

    A single batch can carry rolls for several products (e.g. one roll for
    t-shirts, another for pants), so one batch can serve multiple products.
    The colour is purely informational — it tracks what was physically sent
    and does NOT affect the product or any inventory."""
    __tablename__ = 'factory_fabric_roll'

    id = db.Column(db.Integer, primary_key=True)
    calc_id = db.Column(db.Integer, db.ForeignKey('factory_calculation.id'), nullable=False)
    product_type_id = db.Column(db.Integer, db.ForeignKey('product_type.id'), nullable=True)
    product_name = db.Column(db.String(150))   # typed product name (free text)
    color = db.Column(db.String(50), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)   # how many fabric rolls of this colour
    weight_kg = db.Column(db.Float, default=0.0)                  # total weight of these rolls (kg, e.g. 6.5)
    expected_pieces = db.Column(db.Integer, default=0)            # pieces expected back for this product+colour

    calc = db.relationship('FactoryCalculation',
                           backref=db.backref('fabric_rolls', cascade='all, delete-orphan', lazy=True))
    product_type = db.relationship('ProductType')

    @property
    def product_label(self):
        """Best name for the product this roll is for."""
        if self.product_name:
            return self.product_name
        if self.product_type:
            return self.product_type.name
        return 'Unassigned'

    @property
    def color_hex(self):
        """Swatch colour for this roll's colour (falls back to a neutral grey)."""
        return FABRIC_COLOR_HEX.get((self.color or '').strip().lower(), '#cccccc')

    @property
    def weight_display(self):
        """Weight as 'Xkg Yg' (e.g. 6.5 -> '6kg 500g')."""
        kg = int(self.weight_kg or 0)
        g = round(((self.weight_kg or 0) - kg) * 1000)
        return f'{kg}kg {g}g' if g else f'{kg}kg'

    def __repr__(self):
        return f'<FactoryFabricRoll {self.quantity}× {self.color} for {self.product_label}>'


class FactoryReceipt(db.Model):
    """Each pickup of goods from the factory for a given batch — supports partial receipts."""
    __tablename__ = 'factory_receipt'

    id = db.Column(db.Integer, primary_key=True)
    calculation_id = db.Column(db.Integer, db.ForeignKey('factory_calculation.id'), nullable=False)
    pieces = db.Column(db.Integer, nullable=False)
    cost = db.Column(db.Float, nullable=False, default=0.0)
    breakdown_json = db.Column(db.Text)              # JSON: {"Black": {"S": 5, "M": 3}, ...}
    storage_type_used = db.Column(db.String(50))     # SHARED or AZIZ — captured at receipt time
    received_at = db.Column(db.DateTime, default=datetime.utcnow)
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    calculation = db.relationship('FactoryCalculation', backref=db.backref('receipts', cascade='all, delete-orphan', lazy=True))
    user = db.relationship('User', backref='factory_receipts')


class FactoryDefect(db.Model):
    """Damaged/defective pieces from a factory batch — counted as loss, not as output."""
    __tablename__ = 'factory_defect'

    id = db.Column(db.Integer, primary_key=True)
    calculation_id = db.Column(db.Integer, db.ForeignKey('factory_calculation.id'), nullable=False)
    pieces = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(50), nullable=False)  # 'factory' | 'fabric' | 'other'
    notes = db.Column(db.Text)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow)
    recorded_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    calculation = db.relationship('FactoryCalculation', backref=db.backref('defects', cascade='all, delete-orphan', lazy=True))
    user = db.relationship('User', backref='factory_defects')


class OrderReturn(db.Model):
    """Track returned items against an order. Original order data is never modified."""
    __tablename__ = 'order_return'

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    order_item_id = db.Column(db.Integer, db.ForeignKey('order_item.id'), nullable=True)
    color = db.Column(db.String(50))
    size = db.Column(db.String(20))
    quantity = db.Column(db.Integer, nullable=False)
    amount_refunded = db.Column(db.Float, nullable=False, default=0.0)
    reason = db.Column(db.String(200))
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    order = db.relationship('Order', backref=db.backref('returns', cascade='all, delete-orphan', lazy=True))
    order_item = db.relationship('OrderItem', backref=db.backref('returns', cascade='all, delete-orphan', lazy=True))
    user = db.relationship('User', backref='order_returns')

    def __repr__(self):
        return f'<OrderReturn order={self.order_id} {self.color}/{self.size} qty={self.quantity}>'
