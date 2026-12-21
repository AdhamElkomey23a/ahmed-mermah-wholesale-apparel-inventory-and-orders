import os
import logging

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from sqlalchemy.orm import DeclarativeBase
from werkzeug.middleware.proxy_fix import ProxyFix

# Set up logging
logging.basicConfig(level=logging.DEBUG)

class Base(DeclarativeBase):
    pass

db = SQLAlchemy(model_class=Base)
login_manager = LoginManager()
csrf = CSRFProtect()

# create the app
app = Flask(__name__)
app.secret_key = os.environ.get("SESSION_SECRET")
if not app.secret_key:
    if os.environ.get("FLASK_ENV") == "production" or os.environ.get("VERCEL"):
        raise RuntimeError("SESSION_SECRET environment variable is required in production")
    import secrets
    app.secret_key = secrets.token_hex(32)
    print("WARNING: Using auto-generated SESSION_SECRET for local dev. Sessions will reset on restart.")
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1) # needed for url_for to generate with https

# configure the database
basedir = os.path.abspath(os.path.dirname(__file__))
database_url = os.environ.get("DATABASE_URL")

if database_url:
    # Fix for Neon/Heroku - they use postgres:// but SQLAlchemy needs postgresql://
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    # PostgreSQL configuration — tuned for serverless (Vercel)
    is_serverless = bool(os.environ.get("VERCEL"))
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_recycle": 300,
        "pool_pre_ping": True,
        "pool_size": 1 if is_serverless else 5,
        "max_overflow": 0 if is_serverless else 10,
    }
else:
    # SQLite configuration for local development
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{os.path.join(basedir, 'instance', 'wholesale.db')}"
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_recycle": 300,
        "pool_pre_ping": True,
    }

# initialize extensions
db.init_app(app)
login_manager.init_app(app)
csrf.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Please log in to access this page.'
login_manager.login_message_category = 'info'

@login_manager.user_loader
def load_user(user_id):
    from models import User
    return User.query.get(int(user_id))

@app.after_request
def add_no_cache_headers(response):
    if response.content_type and response.content_type.startswith('text/html'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response

with app.app_context():
    # Import models and routes
    import models
    import routes
    
    # Create all database tables
    db.create_all()
    
    # Create default admin user if it doesn't exist
    from models import User
    from werkzeug.security import generate_password_hash

    admin = User.query.filter_by(username='admin').first()
    if not admin:
        initial_password = os.environ.get('INITIAL_ADMIN_PASSWORD', 'admin123')
        admin = User(
            username='admin',
            email='admin@wholesale.com',
            password_hash=generate_password_hash(initial_password),
            role='admin'
        )
        if initial_password == 'admin123' and (os.environ.get('FLASK_ENV') == 'production' or os.environ.get('VERCEL')):
            print("SECURITY WARNING: admin created with default password 'admin123'. Change it immediately after first login, or set INITIAL_ADMIN_PASSWORD env var before first deploy.")
        db.session.add(admin)
        db.session.commit()
        print("Default admin user created: admin/admin123")
    elif admin.role != 'admin':
        # Ensure existing admin user has admin role
        admin.role = 'admin'
        db.session.commit()
