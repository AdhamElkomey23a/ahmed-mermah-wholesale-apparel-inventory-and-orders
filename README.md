# Ahmed Mermah | Wholesale apparel management

This Flask application tracks wholesale orders from stock selection through delivery, payment, and returns. It also tracks fabric use and finished goods received from the factory.

- **Sales** - Client accounts, distributors, invoices, payments, deliveries, and returns.
- **Inventory and production** - Stock by color and size, stock audits, fabric rolls, yield estimates, receipts, and defects.
- **Finance and staffing** - Expenses, supplier debts, attendance, advances, and payroll.

## About this copy

Source snapshot of WHOLESALE-APP-main from 21 December 2026. Earlier project names appear below. The original folder had no Git history. The local database, database exports, environment settings, and two local database maintenance scripts are excluded. This snapshot cannot restore business records.

## Before running

Install the Python dependencies in requirements.txt. Review .env.example and set environment variables before starting the application. Set a unique INITIAL_ADMIN_PASSWORD before the first run because app.py includes a predictable fallback. Change any existing default administrator password separately. Use a fresh SESSION_SECRET and a separate test database. The scheduled database workflow is included for reference.

## Original README

# WHOLESALE-APP
# the-whole-sale
# ahmedmermah
# ahmedmermah2
