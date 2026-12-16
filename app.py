from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file
from sqlalchemy.orm import joinedload
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta, timezone
from functools import wraps
import os
from dotenv import load_dotenv
load_dotenv()
import cloudinary
import cloudinary.uploader
import cloudinary.api
import csv
import io
import requests

app = Flask(__name__)

# ==========================================
# CONFIGURATION
# ==========================================
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-insecure-key")

app.config.update(
    SESSION_PERMANENT=True,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_REFRESH_EACH_REQUEST=True,
    MAX_CONTENT_LENGTH=16 * 1024 * 1024
)

# ==========================================
# CLOUDINARY CONFIGURATION
# ==========================================
cloudinary.config(
    cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME'),
    api_key=os.environ.get('CLOUDINARY_API_KEY'),
    api_secret=os.environ.get('CLOUDINARY_API_SECRET'),
    secure=True
)

app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', '')

if app.config['SQLALCHEMY_DATABASE_URI'].startswith("postgres://"):
    app.config['SQLALCHEMY_DATABASE_URI'] = app.config['SQLALCHEMY_DATABASE_URI'].replace("postgres://", "postgresql://", 1)

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 10,
    'pool_size': 5,
    'max_overflow': 10
}

def get_myanmar_now():
    """Returns a datetime object set explicitly to Myanmar Time (UTC +6:30)"""
    myanmar_tz = timezone(timedelta(hours=6, minutes=30))
    return datetime.now(myanmar_tz)
    
db = SQLAlchemy(app)

# ==========================================
# DATABASE MODELS
# ==========================================
class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(50), nullable=False, default=lambda: get_myanmar_now().strftime('%Y-%m-%d'))
    source = db.Column(db.String(100), default='-')
    customer = db.Column(db.String(100), nullable=False)
    total_price = db.Column(db.Integer, nullable=False, default=0)
    time = db.Column(db.String(50), default='-')
    address = db.Column(db.Text, default='-')
    delivery_fee = db.Column(db.Text, default='')
    is_paid = db.Column(db.Boolean, nullable=False, default=False)
    payment_date = db.Column(db.String(50), default='')
    payment_method = db.Column(db.String(20), default='')   # cash / kpay / other / kyopay
    is_delivered = db.Column(db.Boolean, nullable=False, default=False)  
    is_folded = db.Column(db.Boolean, nullable=False, default=False)  
    kyo_pay_id = db.Column(db.Integer, db.ForeignKey('kyo_pays.id'), nullable=True)   # set when paid from a Kyo Pay balance
    kyo_pay = db.relationship('KyoPay', foreign_keys=[kyo_pay_id])
    items = db.relationship(
        'OrderItem',
        backref='order',
        cascade="all, delete-orphan",
        lazy='selectin'
    )

class OrderItem(db.Model):
    __tablename__ = 'order_items'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False)
    item_name = db.Column(db.String(200), default='Cake')
    size = db.Column(db.String(50), default='-')
    price = db.Column(db.Integer, default=0)
    remarks = db.Column(db.Text, default='-')
    image_url = db.Column(db.Text, default='')
    flower_image_url = db.Column(db.Text, default='')

class ExpenseCategory(db.Model):
    __tablename__ = 'expense_categories'
    id = db.Column(db.Integer, primary_key=True)
    name_zh = db.Column(db.String(100), nullable=False)   # shown to managers
    name_mm = db.Column(db.String(100), nullable=False)   # shown to staff
    created_at = db.Column(db.DateTime, default=lambda: get_myanmar_now().replace(tzinfo=None))
    flag = db.Column(db.Integer, nullable=False, default=0)   # 1 = 车费 (delivery fee category), excluded from normal expense totals
    subcategories = db.relationship(
        'ExpenseSubCategory',
        backref='category',
        cascade="all, delete-orphan",
        lazy='selectin',
        order_by='ExpenseSubCategory.id'
    )

class ExpenseSubCategory(db.Model):
    __tablename__ = 'expense_subcategories'
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey('expense_categories.id'), nullable=False)
    name_zh = db.Column(db.String(100), nullable=False)
    name_mm = db.Column(db.String(100), nullable=False)

class Expense(db.Model):
    __tablename__ = 'expenses'
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(50), nullable=False, default=lambda: get_myanmar_now().strftime('%Y-%m-%d'))
    category_id = db.Column(db.Integer, db.ForeignKey('expense_categories.id'), nullable=True)
    subcategory_id = db.Column(db.Integer, db.ForeignKey('expense_subcategories.id'), nullable=True)
    remarks = db.Column(db.Text, default='')
    price = db.Column(db.Integer, nullable=False, default=0)
    created_by_role = db.Column(db.String(20), default='')
    category = db.relationship('ExpenseCategory')
    subcategory = db.relationship('ExpenseSubCategory')

class StaffFunding(db.Model):
    __tablename__ = 'staff_fundings'
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(50), nullable=False, default=lambda: get_myanmar_now().strftime('%Y-%m-%d'))
    amount = db.Column(db.Integer, nullable=False, default=0)
    remarks = db.Column(db.Text, default='')
    recorded_by_role = db.Column(db.String(20), default='')
    created_at = db.Column(db.DateTime, default=lambda: get_myanmar_now().replace(tzinfo=None))

class KyoPay(db.Model):
    """A prepayment ("paid in advance") from a source. Its remaining balance is
    amount minus the totals of the paid orders linked to it via Order.kyo_pay_id."""
    __tablename__ = 'kyo_pays'
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.String(50), nullable=False, default=lambda: get_myanmar_now().strftime('%Y-%m-%d'))
    source = db.Column(db.String(100), nullable=False, default='-')
    amount = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=lambda: get_myanmar_now().replace(tzinfo=None))

NAWADAY_SOURCE = 'Nice Flower Shop'
NAWADAY_DISCOUNT_PERCENT = 10

TIAN_SOURCE = 'Tian Tian Flower Shop'
TIAN_DISCOUNT_PERCENT = 10

def _apply_source_discount(source, gross):
    """Order total after source-based discount. Integer MMK, rounded to nearest."""
    gross = int(gross or 0)
    source = (source or '').strip()

    if source == NAWADAY_SOURCE:
        return (gross * (100 - NAWADAY_DISCOUNT_PERCENT) + 50) // 100

    if source == TIAN_SOURCE:
        return (gross * (100 - TIAN_DISCOUNT_PERCENT) + 50) // 100

    return gross
    
# ==========================================
# AUTHENTICATION DECORATORS
# ==========================================
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def manager_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        if session.get('role') != 'manager':
            return redirect(url_for('staff_view'))
        return f(*args, **kwargs)
    return decorated_function

def _is_manager():
    return session.get('role') == 'manager'

def _role_home_redirect(return_qs=None):
    endpoint = 'staff_view' if session.get('role') == 'staff' else 'index'
    target = url_for(endpoint)
    if return_qs:
        return_qs = return_qs.strip()
        if return_qs.startswith('?'):
            return_qs = return_qs[1:]
        if return_qs:
            target = f"{target}?{return_qs}"
    return redirect(target)

# ==========================================
# AUTHENTICATION ROUTES
# ==========================================
@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    portal = request.form.get('portal', 'manager') if request.method == 'POST' else request.args.get('portal', 'manager')

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        portal = request.form.get('portal', 'manager')

        if portal == 'staff':
            if username == "Staff" and password == os.environ.get("STAFF_PASSWORD", ""):
                session.clear()
                session['logged_in'] = True
                session['role'] = 'staff'
                session.permanent = False
                return redirect(url_for('staff_view'))
            error = "员工凭证错误，请重新输入 (Invalid staff credentials)"
            portal = 'staff'
        elif username == "Memory Cake" and password == os.environ.get("MANAGER_PASSWORD", ""):
            session.clear()
            session['logged_in'] = True
            session['role'] = 'manager'
            session.permanent = False
            return redirect(url_for('index'))
        else:
            error = "管理员凭证错误，请重新输入 (Invalid manager credentials)"

    return render_template('login.html', error=error, portal=portal)

@app.route('/logout')
def logout():
    session.clear()
    response = redirect(url_for('login'))
    response.delete_cookie('session')
    return response

# ==========================================
# HELPERS
# ==========================================
@app.before_request
def refresh_session():
    if session.get('logged_in'):
        session.modified = True

def _parse_daily_filters(default_view='day'):
    """
    Daily Records filter, mirroring the Monthly Report filter bar: a
    day / month / year view-mode toggle plus one selected value.

    Returns (view_mode, filter_value) where view_mode is one of
    'day' | 'month' | 'year', and filter_value is the corresponding
    'YYYY-MM-DD' / 'YYYY-MM' / 'YYYY' string.

    `default_view` controls what the page opens to when no ?view= is
    passed in the URL at all (e.g. the manager Daily page defaults to
    'month' so it doesn't just show "today" every time it's opened, while
    the staff Daily page keeps defaulting to 'day').
    """
    if default_view not in ('day', 'month', 'year'):
        default_view = 'day'

    view_mode = request.args.get('view', default_view)
    if view_mode not in ('day', 'month', 'year'):
        view_mode = default_view

    selected_day = (request.args.get('day') or '').strip() or get_myanmar_now().strftime('%Y-%m-%d')
    selected_month = (request.args.get('month') or '').strip() or get_myanmar_now().strftime('%Y-%m')
    selected_year = (request.args.get('year') or '').strip() or get_myanmar_now().strftime('%Y')

    filter_value = {'day': selected_day, 'month': selected_month, 'year': selected_year}[view_mode]
    return view_mode, filter_value, selected_day, selected_month, selected_year

def _safe_price(prices, i):
    """Index-safe price lookup. Staff forms omit price fields entirely
    (prices are manager-only), so `prices` may be shorter than the items
    list, or empty. Missing/blank/invalid values default to 0."""
    try:
        if i < len(prices) and prices[i] not in (None, ''):
            return int(prices[i])
    except (ValueError, TypeError):
        pass
    return 0

def _format_date_display(date_str):
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d')
        weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        return f"{d.strftime('%B %d, %Y')} ({weekdays[d.weekday()]})"
    except ValueError:
        return date_str

def _time_sort_key(order):
    t = (order.time or '').strip()
    for fmt in ('%H:%M', '%I:%M %p', '%I:%M%p', '%H:%M:%S'):
        try:
            parsed = datetime.strptime(t, fmt)
            return parsed.hour * 60 + parsed.minute
        except ValueError:
            continue
    return 24 * 60  # unparseable/blank times sort last

def _group_query_by_day(query):
    """Shared grouping logic: run an already-filtered Order query and bucket
    the results by date, newest first. Used by both the on-page dashboard
    (day / month / year) and the /api/export_orders endpoint (day / month /
    year), so the two can never disagree on shape."""
    orders = query.order_by(Order.date.desc(), Order.id.desc()).all()

    recent_cutoff = (get_myanmar_now() - timedelta(days=30)).strftime('%Y-%m-%d')

    groups = {}
    for order in orders:
        order.is_recent = order.date >= recent_cutoff  # controls Cloudinary URL visibility on-page
        groups.setdefault(order.date, []).append(order)

    orders_by_day = []
    for date in sorted(groups.keys(), reverse=True):
        day_orders = sorted(groups[date], key=_time_sort_key)
        orders_by_day.append({
            'date': date,
            'date_display': _format_date_display(date),
            'orders': day_orders,
            'order_count': len(day_orders),
            'day_total': sum(o.total_price for o in day_orders),
        })

    return orders_by_day

def _fetch_orders_for_period(mode, value, source=None, payment_status=None):
    """Fetches orders scoped to a single day, a whole month, or a whole
    year, grouped by day. Shared by the on-page Daily Records dashboard
    and the /api/export_orders PDF-export feed, so the two can never drift
    out of sync.

    `source`, when given, restricts results to orders whose source exactly
    matches it (manager-only "Filter by Source" control on the Daily
    Records page)."""
    query = Order.query.options(joinedload(Order.items))

    if mode == 'day' and value:
        query = query.filter(Order.date == value)
    elif mode == 'range' and value:
        date_from, _, date_to = value.partition('..')
        query = query.filter(Order.date >= date_from, Order.date <= date_to)
    elif mode in ('month', 'year') and value:
        query = query.filter(Order.date.like(f"{value}%"))
    else:
        cutoff = (get_myanmar_now() - timedelta(days=30)).strftime('%Y-%m-%d')
        query = query.filter(Order.date >= cutoff)

    if source:
        query = query.filter(Order.source == source)

    if payment_status == 'paid':
        query = query.filter(Order.is_paid == True)
    elif payment_status == 'unpaid':
        query = query.filter(Order.is_paid == False)

    return _group_query_by_day(query)

# Kept as a thin alias: some code/comments still refer to the "grouped by
# day" helper by its original name.
_fetch_orders_grouped_by_day = _fetch_orders_for_period
_fetch_orders_for_export = _fetch_orders_for_period

def _apply_period_filter(query, date_column, mode, value):
    """Applies the same day/month/year/range date filter used across Daily
    Records, Expenses, and Monthly Report to any query + date column."""
    if mode == 'day' and value:
        return query.filter(date_column == value)
    elif mode == 'range' and value:
        date_from, _, date_to = value.partition('..')
        return query.filter(date_column >= date_from, date_column <= date_to)
    elif mode in ('month', 'year') and value:
        return query.filter(date_column.like(f"{value}%"))
    return query
    
def _available_years():
    years = sorted({
        r[0][:4]
        for r in Order.query.with_entities(Order.date).distinct().all()
        if r[0] and len(r[0]) >= 4
    }, reverse=True)
    return years or [get_myanmar_now().strftime('%Y')]

def _valid_iso_date(s):
    try:
        datetime.strptime(s or '', '%Y-%m-%d')
        return True
    except ValueError:
        return False

def _parse_range_args(date_from, date_to):
    """Returns (from, to) as valid ISO dates, swapped if reversed.
    Anything missing/invalid falls back to today."""
    today = get_myanmar_now().strftime('%Y-%m-%d')
    date_from = date_from if _valid_iso_date(date_from) else today
    date_to = date_to if _valid_iso_date(date_to) else today
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    return date_from, date_to
    
def _daily_view_context(filter_action, default_view='day'):
    view_mode, filter_value, selected_day, selected_month, selected_year = _parse_daily_filters(default_view)
    # Manager-only "Filter by Source" control on the Daily Records filter
    # bar. Staff never send this param (they have no UI for it), so it's
    # always empty for the staff view — kept in this shared helper anyway
    # so the two views can never drift apart on filtering logic.
    selected_source = (request.args.get('source') or '').strip()
    selected_from, selected_to = _parse_range_args(
        (request.args.get('from') or '').strip(),
        (request.args.get('to') or '').strip()
    )
    if request.args.get('view') == 'range':
        view_mode = 'range'
        filter_value = f"{selected_from}..{selected_to}"
    orders_by_day = _fetch_orders_for_period(view_mode, filter_value, source=selected_source or None)
    total_orders = sum(d['order_count'] for d in orders_by_day)
    total_revenue = sum(d['day_total'] for d in orders_by_day)

    return {
        'orders_by_day': orders_by_day,
        'view_mode': view_mode,
        'selected_day': selected_day,
        'selected_month': selected_month,
        'selected_year': selected_year,
        'selected_source': selected_source,
        'available_years': _available_years(),
        'filter_action': filter_action,
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'selected_from': selected_from,
        'selected_to': selected_to,
    }

def _export_params_for_ctx(ctx):
    """Builds the {day|month|year: value} dict (plus source, if active)
    that describes 'whatever period is currently on screen'. Shared by the
    Daily page's PDF-export button (index()) and the AJAX filter-refresh
    endpoint (api_daily_records_html()) so the two can never drift apart."""
    if ctx['view_mode'] == 'day':
        export_params = {'day': ctx['selected_day']}
        period_value = ctx['selected_day']
    elif ctx['view_mode'] == 'range':
        export_params = {'date_from': ctx['selected_from'], 'date_to': ctx['selected_to']}
        period_value = f"{ctx['selected_from']}_to_{ctx['selected_to']}"
    elif ctx['view_mode'] == 'month':
        export_params = {'month': ctx['selected_month']}
        period_value = ctx['selected_month']
    else:
        export_params = {'year': ctx['selected_year']}
        period_value = ctx['selected_year']

    if ctx.get('selected_source'):
        export_params['source'] = ctx['selected_source']

    return export_params, period_value

def _serialize_order_for_export(o):
    return {
        'id': o.id,
        'date': o.date,
        'customer': o.customer,
        'source': o.source,
        'time': o.time,
        'address': o.address,
        'delivery_fee': o.delivery_fee or '',
        'total_price': o.total_price,
        'is_paid': bool(o.is_paid),
        'payment_date': o.payment_date or '',
        'items': [
            {
                'item_name': it.item_name,
                'size': it.size,
                'price': it.price,
                'remarks': it.remarks,
                'image_url': it.image_url or '',
                'flower_image_url': it.flower_image_url or '',
            }
            for it in o.items
        ],
    }

def _extract_cloudinary_public_id(url):
    """Given a Cloudinary secure_url, return its public_id (including folder), or None."""
    if not url or 'cloudinary.com' not in url or '/upload/' not in url:
        return None
    try:
        after_upload = url.split('/upload/', 1)[1]
        parts = after_upload.split('/')
        # Drop the version segment, e.g. 'v1728490213'
        if parts and parts[0].startswith('v') and parts[0][1:].isdigit():
            parts = parts[1:]
        path_with_ext = '/'.join(parts)
        public_id = path_with_ext.rsplit('.', 1)[0]  # strip file extension
        return public_id or None
    except Exception:
        return None

def _delete_cloudinary_asset(url):
    """Best-effort delete of a Cloudinary image given its stored URL. Never raises."""
    public_id = _extract_cloudinary_public_id(url)
    if not public_id:
        return
    try:
        result = cloudinary.uploader.destroy(public_id, resource_type="image")
        print(f"[Cloudinary] destroy {public_id}: {result.get('result')}")
    except Exception as e:
        print(f"[Cloudinary DELETE ERROR] {public_id}: {e}")
# ==========================================
# MAIN ROUTES
# ==========================================
@app.route('/')
@manager_required
def index():
    db.session.remove()
    # Manager Daily view opens to "this month" by default (instead of
    # "today") so it isn't just showing a near-empty single day every time
    # the page loads. Explicitly passing ?view=day/year still works as usual.
    ctx = _daily_view_context(url_for('index'), default_view='month')

    # The PDF export button re-uses whichever filter (day/month/year, plus
    # source if one is active) is currently active on the page, instead of
    # opening its own picker.
    export_params, period_value = _export_params_for_ctx(ctx)
    categories_json, _cats = _serialize_categories()

    return render_template(
        'daily.html', active_page='daily', readonly=False, show_payment=True,
        export_params=export_params, period_value=period_value,
        categories_json=categories_json, **ctx
    )
    
@app.route('/staff')
@login_required
def staff_view():
    if session.get('role') == 'manager':
        return redirect(url_for('index'))
    db.session.remove()
    ctx = _daily_view_context(url_for('staff_view'))
    return render_template('staff_daily.html', active_page='staff', readonly=True, show_payment=False, **ctx)

@app.route('/api/daily_records_html')
@login_required
def api_daily_records_html():
    """Lightweight JSON+HTML feed for the Daily Records filter bar.

    Returns just the order-card markup (partials/daily_records_orders.html)
    plus the updated summary numbers for whatever day/month/year (and
    source, manager-only) was requested. This is what lets switching
    periods on the Daily Records page swap the results in place instead of
    doing a full page reload — the filter bar, search box, and scroll
    position never move.

    Works for both roles (unlike /api/export_orders, which is manager-only
    and returns the heavier full order+image payload used for PDF export)."""
    db.session.remove()

    is_staff = session.get('role') == 'staff'
    if is_staff:
        ctx = _daily_view_context(url_for('staff_view'))
        readonly, show_payment = True, False
    else:
        ctx = _daily_view_context(url_for('index'), default_view='month')
        readonly, show_payment = False, True

    html = render_template(
        'partials/daily_records_orders.html',
        orders_by_day=ctx['orders_by_day'], readonly=readonly, show_payment=show_payment
    )
    export_params, period_value = _export_params_for_ctx(ctx)

    payload = {
        'html': html,
        'total_orders': ctx['total_orders'],
        'total_revenue': ctx['total_revenue'],
        'day_count': len(ctx['orders_by_day']),
        'export_params': export_params,
        'period_value': period_value,
    }
    db.session.remove()
    return jsonify(payload)

@app.route('/api/export_orders')
@manager_required
def api_export_orders():
    """JSON data feed for the client-side PDF export on the Daily page.
    Returns orders grouped by day, same shape the on-page dashboard uses,
    scoped to a single day, a whole month, or a whole year, and optionally
    to a single source (mirrors the manager-only Filter by Source control).

    Kept manager-only and JSON-only (no page render, no image-hosting
    special-casing) so it stays fast even for a full year of orders."""
    db.session.remove()

    day = (request.args.get('day') or '').strip()
    month = (request.args.get('month') or '').strip()
    year = (request.args.get('year') or '').strip()
    view = (request.args.get('view') or '').strip()
    source = (request.args.get('source') or '').strip()
    payment_status = (request.args.get('status') or '').strip().lower()
    if payment_status not in ('paid', 'unpaid'):
        payment_status = ''

    date_from = (request.args.get('date_from') or '').strip()
    date_to = (request.args.get('date_to') or '').strip()

    if date_from and date_to:
        a, b = _parse_range_args(date_from, date_to)
        mode, value = 'range', f"{a}..{b}"
    elif day:
        mode, value = 'day', day
    elif month:
        mode, value = 'month', month
    elif year or view == 'year':
        mode, value = 'year', (year or get_myanmar_now().strftime('%Y'))
    else:
        mode, value = 'all', ''

    groups = _fetch_orders_for_period(
        mode, value,
        source=source or None,
        payment_status=payment_status or None
    )
    total_orders = sum(g['order_count'] for g in groups)
    total_revenue = sum(g['day_total'] for g in groups)

    payload = {
        'mode': mode,
        'value': value,
        'source': source,
        'status': payment_status,
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'orders_by_day': [
            {
                'date': g['date'],
                'date_display': g['date_display'],
                'order_count': g['order_count'],
                'day_total': g['day_total'],
                'orders': [_serialize_order_for_export(o) for o in g['orders']],
            }
            for g in groups
        ],
    }
    db.session.remove()
    return jsonify(payload)


@app.route('/add_order', methods=['POST'])
@login_required
def add_order():
    # Only managers are allowed to mark an order as paid. Staff never send
    # this field at all (it's removed from their form), but we also guard
    # server-side in case of a crafted request.
    if _is_manager():
        is_paid = request.form.get('is_paid') == 'on'
        payment_date = request.form.get('payment_date') or ''
    else:
        is_paid = False
        payment_date = ''

    order_date = request.form.get('date')
    source = request.form.get('source') or '-'
    customer = request.form.get('customer')
    time = request.form.get('time') or '-'
    address = request.form.get('address') or '-'
    delivery_fee = request.form.get('delivery_fee') or ''

    item_names = request.form.getlist('item_name[]')
    sizes = request.form.getlist('size[]')
    prices = request.form.getlist('item_price[]')
    remarks_list = request.form.getlist('remarks[]')

    uploaded_flowers = request.files.getlist('flowerImage[]')
    uploaded_cakes = request.files.getlist('cakeImage[]')

    new_order = Order(
        date=order_date, source=source, customer=customer, total_price=0, time=time, address=address,
        delivery_fee=delivery_fee, is_paid=is_paid, payment_date=payment_date
    )
    db.session.add(new_order)
    db.session.flush()

    calculated_total = 0
    timestamp_prefix = int(datetime.now().timestamp())

    for i in range(len(item_names)):
        item_price = _safe_price(prices, i)
        calculated_total += item_price

        flower_url = ""
        if i < len(uploaded_flowers):
            f_file = uploaded_flowers[i]
            if f_file and f_file.filename != '':
                try:
                    f_file.stream.seek(0)
                    result = cloudinary.uploader.upload(
                        f_file.stream,
                        folder="memory_cake/flowers",
                        public_id=f"{timestamp_prefix}_flr_{i}",
                        overwrite=True,
                        resource_type="image"
                    )
                    flower_url = result['secure_url']
                    print(f"[Cloudinary] flower uploaded OK: {flower_url}")
                except Exception as e:
                    err = f"图片上传失败 flower item {i+1}: {e}"
                    print(f"[Cloudinary ERROR] {err}")
                    flash(err, 'error')

        cake_url = ""
        if i < len(uploaded_cakes):
            c_file = uploaded_cakes[i]
            if c_file and c_file.filename != '':
                try:
                    c_file.stream.seek(0)
                    result = cloudinary.uploader.upload(
                        c_file.stream,
                        folder="memory_cake/cakes",
                        public_id=f"{timestamp_prefix}_cke_{i}",
                        overwrite=True,
                        resource_type="image"
                    )
                    cake_url = result['secure_url']
                    print(f"[Cloudinary] cake uploaded OK: {cake_url}")
                except Exception as e:
                    err = f"图片上传失败 cake item {i+1}: {e}"
                    print(f"[Cloudinary ERROR] {err}")
                    flash(err, 'error')

        sub_item = OrderItem(
            order_id=new_order.id,
            item_name=item_names[i] or 'Cake',
            size=sizes[i] or '-',
            price=item_price,
            remarks=remarks_list[i] or '-',
            image_url=cake_url,
            flower_image_url=flower_url
        )
        db.session.add(sub_item)

        new_order.total_price = _apply_source_discount(source, calculated_total)
    db.session.commit()
    db.session.remove()
    return _role_home_redirect(request.form.get('return_qs', ''))

@app.route('/delete_order/<int:id>', methods=['GET', 'POST'])
@login_required
def delete_order(id):
    order = Order.query.options(joinedload(Order.items)).get_or_404(id)
    try:
        for item in order.items:
            if item.image_url:
                _delete_cloudinary_asset(item.image_url)
            if item.flower_image_url:
                _delete_cloudinary_asset(item.flower_image_url)

        db.session.delete(order)
        db.session.commit()
        flash("Order deleted successfully.")
    except Exception as e:
        db.session.rollback()
        print("DELETE ERROR:", e)
        flash("Failed to delete order. Please try again.")
    finally:
        db.session.remove()
    return _role_home_redirect(request.values.get('return_qs', ''))

@app.route('/edit_order/<int:order_id>', methods=['POST'])
@login_required
def edit_order(order_id):
    order = Order.query.get_or_404(order_id)
    order.date = request.form.get('date')
    order.source = request.form.get('source') or '-'
    order.customer = request.form.get('customer')
    order.time = request.form.get('time') or '-'
    order.address = request.form.get('address') or '-'
    order.delivery_fee = request.form.get('delivery_fee') or ''

    names = request.form.getlist('edit_item_name[]')
    sizes = request.form.getlist('edit_size[]')
    prices = request.form.getlist('edit_price[]')
    remarks = request.form.getlist('edit_remarks[]')

    old_cake_images = request.form.getlist('old_cake_image[]')
    old_flower_images = request.form.getlist('old_flower_image[]')
    new_cake_files = request.files.getlist('editCakeImage[]')
    new_flower_files = request.files.getlist('editFlowerImage[]')
    timestamp_prefix = int(datetime.now().timestamp())

    # Snapshot every image URL this order currently owns, BEFORE any DB changes.
    existing_items = OrderItem.query.filter_by(order_id=order.id).all()
    urls_before = set()
    for oi in existing_items:
        if oi.image_url:
            urls_before.add(oi.image_url)
        if oi.flower_image_url:
            urls_before.add(oi.flower_image_url)

    urls_after = set()

    try:
        OrderItem.query.filter_by(order_id=order.id).delete()
        total_price = 0

        for i in range(len(names)):
            if not names[i].strip():
                continue
            price = _safe_price(prices, i)
            total_price += price

            cake_url = old_cake_images[i] if i < len(old_cake_images) else ''
            if i < len(new_cake_files):
                c_file = new_cake_files[i]
                if c_file and c_file.filename != '':
                    try:
                        c_file.stream.seek(0)
                        result = cloudinary.uploader.upload(
                            c_file.stream,
                            folder="memory_cake/cakes",
                            public_id=f"{timestamp_prefix}_editcke_{i}",
                            overwrite=True,
                            resource_type="image"
                        )
                        cake_url = result['secure_url']
                        print(f"[Cloudinary] edit cake uploaded OK: {cake_url}")
                    except Exception as e:
                        err = f"图片上传失败 edit cake item {i+1}: {e}"
                        print(f"[Cloudinary ERROR] {err}")
                        flash(err, 'error')

            flower_url = old_flower_images[i] if i < len(old_flower_images) else ''
            if i < len(new_flower_files):
                f_file = new_flower_files[i]
                if f_file and f_file.filename != '':
                    try:
                        f_file.stream.seek(0)
                        result = cloudinary.uploader.upload(
                            f_file.stream,
                            folder="memory_cake/flowers",
                            public_id=f"{timestamp_prefix}_editflr_{i}",
                            overwrite=True,
                            resource_type="image"
                        )
                        flower_url = result['secure_url']
                        print(f"[Cloudinary] edit flower uploaded OK: {flower_url}")
                    except Exception as e:
                        err = f"图片上传失败 edit flower item {i+1}: {e}"
                        print(f"[Cloudinary ERROR] {err}")
                        flash(err, 'error')

            if cake_url:
                urls_after.add(cake_url)
            if flower_url:
                urls_after.add(flower_url)

            new_item = OrderItem(
                order_id=order.id,
                item_name=names[i],
                size=sizes[i] if i < len(sizes) else '-',
                price=price,
                remarks=remarks[i] if i < len(remarks) else '-',
                image_url=cake_url,
                flower_image_url=flower_url
            )
            db.session.add(new_item)

        order.total_price = _apply_source_discount(order.source, total_price)
        db.session.commit()

        # Anything that existed before but isn't referenced anymore = orphaned. Clean it up.
        orphaned_urls = urls_before - urls_after
        for url in orphaned_urls:
            _delete_cloudinary_asset(url)

        flash('Order updated successfully.')
    except Exception as e:
        db.session.rollback()
        print("EDIT ERROR:", e)
        flash("Failed to update order. Please try again.")
    finally:
        db.session.remove()

    return _role_home_redirect(request.form.get('return_qs', ''))

# ==========================================
# REPORTING
# ==========================================
def _normalize_source(source):
    source = (source or '').strip()
    if source in ['', '-']:
        return 'Other'
    return source

def _period_date(order, date_basis):
    """Which date string to bucket this order into, depending on basis."""
    if date_basis == 'paid':
        return order.payment_date or ''
    return order.date or ''

def _compute_monthly_report(view_mode, selected_month, selected_year, date_basis='order'):

    # Default to order date now, so stats include ALL orders (paid + unpaid),
    # not just paid ones. 'paid' is still supported if ever passed explicitly.
    if date_basis not in ('paid', 'order'):
        date_basis = 'order'

    # Which date should control the report?
    # DEFAULT: order date (all orders)
    # Only use payment_date if user explicitly selects "paid"
    date_col = (
        Order.payment_date
        if date_basis == 'paid'
        else Order.date
    )

    if view_mode == 'year':
        date_filter = f"{selected_year}%"
        period_label = selected_year
    else:
        date_filter = f"{selected_month}%"
        period_label = selected_month

    # Filter ONLY by the selected date column.
    query = (
        Order.query
        .options(joinedload(Order.items))
        .filter(date_col.like(date_filter))
    )

    # Paid-date mode = only paid orders (payment_date only exists for paid
    # orders anyway). This branch is now opt-in only, not the default.
    if date_basis == 'paid':
        query = query.filter(
            Order.is_paid == True
        )

    monthly_orders = query.all()

    total_revenue = sum(order.total_price for order in monthly_orders)
    total_orders = len(monthly_orders)
    avg_ticket = total_revenue / total_orders if total_orders else 0
    unique_customers = len(set(o.customer for o in monthly_orders if o.customer))

    source_revenue = {}
    for order in monthly_orders:
        source = _normalize_source(order.source)
        source_revenue[source] = source_revenue.get(source, 0) + order.total_price

    channels = []
    for source, revenue in source_revenue.items():
        percentage = round((revenue / total_revenue) * 100) if total_revenue else 0
        channels.append({'name': source, 'revenue': revenue, 'percentage': percentage})
    channels.sort(key=lambda x: x['revenue'], reverse=True)

    item_stats = {}
    total_items_count = 0
    for order in monthly_orders:
        for item in order.items:
            total_items_count += 1
            item_name = item.item_name or 'Unknown'
            size = item.size or '-'
            price = item.price or 0
            if item_name not in item_stats:
                item_stats[item_name] = {'count': 0, 'revenue': 0, 'sizes': set()}
            item_stats[item_name]['count'] += 1
            item_stats[item_name]['revenue'] += price
            if size != '-':
                item_stats[item_name]['sizes'].add(size)

    top_items = []
    for name, stats in item_stats.items():
        top_items.append({
            'name': name,
            'sizes': ' / '.join(stats['sizes']) if stats['sizes'] else 'Standard',
            'count': stats['count'],
            'revenue': stats['revenue']
        })
    top_items.sort(key=lambda x: x['count'], reverse=True)
    top_items_all = top_items
    top_items = top_items[:10]

    profit_margin = 58
    estimated_profit = int(total_revenue * profit_margin / 100)
    items_per_order = round(total_items_count / total_orders, 1) if total_orders else 0
    canceled_orders = sum(1 for o in monthly_orders if o.total_price == 0)
    refund_rate = round(canceled_orders / total_orders * 100, 1) if total_orders else 0

    if view_mode == 'year':
        trend_labels = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                        'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        trend_data = [0] * 12
        for order in monthly_orders:
            d = _period_date(order, date_basis)
            try:
                m = int(d.split('-')[1]) - 1
                if 0 <= m < 12:
                    trend_data[m] += order.total_price
            except (ValueError, IndexError):
                pass
        num_periods = 12
    else:
        year, month = map(int, selected_month.split('-'))
        if month == 12:
            num_days = (datetime(year + 1, 1, 1) - datetime(year, month, 1)).days
        else:
            num_days = (datetime(year, month + 1, 1) - datetime(year, month, 1)).days

        daily_map = {f"{selected_month}-{str(day).zfill(2)}": 0 for day in range(1, num_days + 1)}
        for order in monthly_orders:
            d = _period_date(order, date_basis)
            if d in daily_map:
                daily_map[d] += order.total_price

        trend_labels = [f"{i}" for i in range(1, num_days + 1)]
        trend_data = [daily_map[f"{selected_month}-{str(i).zfill(2)}"] for i in range(1, num_days + 1)]
        num_periods = num_days

    if view_mode == 'year':
        past_filter = date_col < f"{selected_year}-01-01"
    else:
        past_filter = date_col < f"{selected_month}-01"

    past_query = Order.query.filter(past_filter)
    if date_basis == 'paid':
        past_query = past_query.filter(Order.is_paid == True)
    past_customers = set(
        r[0].strip()
        for r in past_query.with_entities(Order.customer).all()
        if r[0]
    )
    current_customers = set(o.customer.strip() for o in monthly_orders if o.customer)
    returning_count = sum(1 for c in current_customers if c in past_customers)
    new_count = len(current_customers) - returning_count
    customer_split_data = [new_count, returning_count]

    weekday_sales = {'Mon': 0, 'Tue': 0, 'Wed': 0, 'Thu': 0, 'Fri': 0, 'Sat': 0, 'Sun': 0}
    weekday_names = list(weekday_sales.keys())
    for order in monthly_orders:
        d = _period_date(order, date_basis)
        try:
            dt = datetime.strptime(d, "%Y-%m-%d")
            weekday_sales[weekday_names[dt.weekday()]] += order.total_price
        except ValueError:
            pass

    weekday_labels = list(weekday_sales.keys())
    weekday_data = list(weekday_sales.values())

    customer_stats = {}
    for order in monthly_orders:
        name = order.customer.strip()
        source = _normalize_source(order.source)
        if name not in customer_stats:
            customer_stats[name] = {'orders': 0, 'revenue': 0, 'sources': {}}
        customer_stats[name]['orders'] += 1
        customer_stats[name]['revenue'] += order.total_price
        customer_stats[name]['sources'][source] = customer_stats[name]['sources'].get(source, 0) + 1

    top_customers_all = []
    for name, stats in customer_stats.items():
        primary_source = max(stats['sources'], key=stats['sources'].get) if stats['sources'] else 'Other'
        top_customers_all.append({'name': name, 'orders': stats['orders'], 'revenue': stats['revenue'], 'source': primary_source})
    top_customers_all.sort(key=lambda x: x['revenue'], reverse=True)
    top_customers = top_customers_all[:10]

    forecast_revenue = 0
    if trend_data and view_mode == 'month':
        avg_recent = sum(trend_data[-7:]) / min(7, len(trend_data))
        forecast_revenue = int(avg_recent * num_periods)

    return {
        'period_label': period_label,
        'date_basis': date_basis,
        'total_revenue': total_revenue,
        'total_orders': total_orders,
        'avg_ticket': int(avg_ticket),
        'unique_customers': unique_customers,
        'channels': channels,
        'top_items': top_items,
        'top_items_all': top_items_all,
        'estimated_profit': estimated_profit,
        'profit_margin': profit_margin,
        'items_per_order': items_per_order,
        'canceled_orders': canceled_orders,
        'refund_rate': refund_rate,
        'new_customers': new_count,
        'returning_customers': returning_count,
        'trend_labels': trend_labels,
        'trend_data': trend_data,
        'customer_split_data': customer_split_data,
        'weekday_labels': weekday_labels,
        'weekday_data': weekday_data,
        'top_customers': top_customers,
        'top_customers_all': top_customers_all,
        'forecast_revenue': forecast_revenue,
    }


@app.route('/monthly')
@manager_required
def monthly():
    db.session.remove()
    db.session.expire_all()

    view_mode = request.args.get('view', 'month')
    selected_month = request.args.get('month', get_myanmar_now().strftime('%Y-%m'))
    selected_year = request.args.get('year', get_myanmar_now().strftime('%Y'))
    date_basis = request.args.get('date_basis', 'order')
    if date_basis not in ('paid', 'order'):
        date_basis = 'order'

    report = _compute_monthly_report(view_mode, selected_month, selected_year, date_basis)

    available_years = _available_years()

    return render_template(
        'monthly.html',
        active_page='monthly',
        view_mode=view_mode,
        selected_month=selected_month,
        selected_year=selected_year,
        available_years=available_years,
        **report
    )


@app.route('/monthly/export')
@manager_required
def monthly_export():
    view_mode = request.args.get('view', 'month')
    selected_month = request.args.get('month', get_myanmar_now().strftime('%Y-%m'))
    selected_year = request.args.get('year', get_myanmar_now().strftime('%Y'))
    date_basis = request.args.get('date_basis', 'order')
    if date_basis not in ('paid', 'order'):
        date_basis = 'order'

    report = _compute_monthly_report(view_mode, selected_month, selected_year, date_basis)

    buf = io.StringIO()
    writer = csv.writer(buf)

    writer.writerow(['Memory Cake — 业务报表 Business Report'])
    writer.writerow(['Period', report['period_label']])
    writer.writerow(['Date Basis', 'Payment Date' if date_basis == 'paid' else 'Order Date'])
    writer.writerow([])

    writer.writerow(['SUMMARY'])
    writer.writerow(['Gross Revenue (MMK)', report['total_revenue']])
    writer.writerow(['Completed Orders', report['total_orders']])
    writer.writerow(['Average Ticket (MMK)', report['avg_ticket']])
    writer.writerow(['Active Customers', report['unique_customers']])
    writer.writerow(['Estimated Gross Profit (MMK)', report['estimated_profit']])
    writer.writerow(['Profit Margin (%)', report['profit_margin']])
    writer.writerow(['Void Rate (%)', report['refund_rate']])
    writer.writerow(['Canceled/Zero-Value Orders', report['canceled_orders']])
    writer.writerow(['Items per Order', report['items_per_order']])
    writer.writerow(['New Customers', report['new_customers']])
    writer.writerow(['Returning Customers', report['returning_customers']])
    writer.writerow([])

    writer.writerow(['CHANNEL BREAKDOWN'])
    writer.writerow(['Channel', 'Revenue (MMK)', 'Percentage'])
    for c in report['channels']:
        writer.writerow([c['name'], c['revenue'], f"{c['percentage']}%"])
    writer.writerow([])

    writer.writerow(['TOP SELLING ITEMS'])
    writer.writerow(['Rank', 'Item Name', 'Common Sizes', 'Units Sold', 'Revenue (MMK)'])
    for i, item in enumerate(report['top_items_all'], start=1):
        writer.writerow([i, item['name'], item['sizes'], item['count'], item['revenue']])
    writer.writerow([])

    writer.writerow(['TOP CUSTOMERS'])
    writer.writerow(['Rank', 'Customer', 'Primary Source', 'Orders', 'Revenue (MMK)'])
    for i, c in enumerate(report['top_customers_all'], start=1):
        writer.writerow([i, c['name'], c['source'], c['orders'], c['revenue']])

    mem = io.BytesIO(('\ufeff' + buf.getvalue()).encode('utf-8'))
    label = report['period_label']
    filename = f"Memory_Cake_Report_{label}.csv"
    return send_file(mem, mimetype='text/csv', as_attachment=True, download_name=filename)


@app.route('/check-cloudinary')
@manager_required
def check_cloudinary():
    """Diagnostic: verify Cloudinary credentials are loaded and working."""
    cfg = cloudinary.config()
    cloud = cfg.cloud_name or 'NOT SET'
    key = cfg.api_key or 'NOT SET'
    secret = '✅ set' if cfg.api_secret else '❌ NOT SET'
    try:
        result = cloudinary.api.ping()
        ping = f"✅ {result}"
    except Exception as e:
        ping = f"❌ {e}"
    return (
        f"<b>cloud_name:</b> {cloud}<br>"
        f"<b>api_key:</b> {key}<br>"
        f"<b>api_secret:</b> {secret}<br>"
        f"<b>ping:</b> {ping}<br><br>"
        f"<a href='/'>← Back to app</a>"
    )


@app.route('/debug-upload')
@manager_required
def debug_upload():
    """Test Cloudinary config and do a real tiny upload to confirm it works end-to-end."""
    import io
    lines = []
    cfg = cloudinary.config()
    lines.append(f"<b>cloud_name:</b> {cfg.cloud_name or '❌ NOT SET'}")
    lines.append(f"<b>api_key:</b> {cfg.api_key or '❌ NOT SET'}")
    lines.append(f"<b>api_secret:</b> {'✅ set' if cfg.api_secret else '❌ NOT SET'}")

    # Ping
    try:
        ping = cloudinary.api.ping()
        lines.append(f"<b>ping:</b> ✅ {ping.get('status')}")
    except Exception as e:
        lines.append(f"<b>ping:</b> ❌ {e}")
        return "<br>".join(lines) + "<br><br><a href='/'>← Back</a>"

    # Attempt a real upload of a 1×1 white PNG
    try:
        tiny_png = (
            b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01'
            b'\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00'
            b'\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18'
            b'\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
        )
        result = cloudinary.uploader.upload(
            io.BytesIO(tiny_png),
            folder="memory_cake/test",
            public_id="debug_ping_test",
            overwrite=True,
            resource_type="image"
        )
        lines.append(f"<b>test upload:</b> ✅ <a href='{result['secure_url']}' target='_blank'>{result['secure_url']}</a>")
    except Exception as e:
        lines.append(f"<b>test upload:</b> ❌ {e}")

    return "<br>".join(lines) + "<br><br><a href='/'>← Back</a>"


@app.route('/test-upload-form', methods=['GET', 'POST'])
@manager_required
def test_upload_form():
    """Simple isolated upload test to diagnose form file delivery.

    Use ?mode=raw to inspect the unparsed WSGI body (proves whether bytes
    arrive at all at the gunicorn/WSGI layer).
    Use ?mode=files (default) to run the normal Werkzeug file-parsing path.
    These two modes are mutually exclusive in a single request: reading the
    raw body first will exhaust the stream and request.files will then
    always report empty, which would falsely look like the bug itself.
    """
    mode = request.args.get('mode', 'files')

    if request.method == 'POST':
        lines = []

        # Headers are always safe to read; they don't touch the body stream.
        environ = request.environ
        lines.append("<b>Mode:</b> " + mode)
        lines.append("<b>CONTENT_LENGTH header:</b> " + str(environ.get('CONTENT_LENGTH', '<not set>')))
        lines.append("<b>CONTENT_TYPE header:</b> " + str(environ.get('CONTENT_TYPE', '<not set>')))
        lines.append("<b>Transfer-Encoding header:</b> " + str(environ.get('HTTP_TRANSFER_ENCODING', '<not set>')))
        lines.append("<b>wsgi.input type:</b> " + str(type(environ.get('wsgi.input'))))

        if mode == 'raw':
            # This branch deliberately does NOT touch request.files/request.form.
            try:
                raw_body = request.get_data(cache=True, parse_form_data=False)
                lines.append("<b>Raw body length via get_data():</b> " + str(len(raw_body)))
                if len(raw_body) > 0:
                    lines.append("<b>Raw body first 300 bytes (repr):</b> " + repr(raw_body[:300]))
                    lines.append("<b>Raw body last 100 bytes (repr):</b> " + repr(raw_body[-100:]))
                else:
                    lines.append("<b>Raw body is EMPTY at the WSGI layer — bytes never reached gunicorn/Flask. Look at the reverse proxy / client, not the Python code.</b>")
            except Exception as e:
                lines.append("<b>get_data() raised:</b> " + repr(e))

        else:
            # Normal high-level Werkzeug form/file parsing path (this is what
            # the rest of the app actually uses for real uploads).
            file_keys = list(request.files.keys())
            form_keys = list(request.form.keys())
            lines.append("<b>Files in request:</b> " + str(file_keys))
            lines.append("<b>Form fields:</b> " + str(form_keys))

            uploaded = request.files.get('testfile')
            if not uploaded:
                lines.append("<b>No file received — form not sending files</b>")
            elif uploaded.filename == '':
                lines.append("<b>File received but filename is empty</b>")
            else:
                lines.append("<b>File received:</b> " + uploaded.filename + " (" + uploaded.content_type + ")")
                lines.append("<b>uploaded.content_length attr:</b> " + str(getattr(uploaded, 'content_length', '<n/a>')))
                try:
                    pos_before = uploaded.stream.tell()
                    lines.append("<b>stream position before read:</b> " + str(pos_before))
                except Exception as e:
                    lines.append("<b>stream.tell() failed:</b> " + repr(e))
                uploaded.stream.seek(0)
                file_bytes = uploaded.stream.read()
                lines.append("<b>Bytes read:</b> " + str(len(file_bytes)))
                if len(file_bytes) > 0:
                    try:
                        result = cloudinary.uploader.upload(
                            file_bytes,
                            folder="memory_cake/test",
                            public_id="test_real_upload",
                            overwrite=True,
                            resource_type="image"
                        )
                        url = result['secure_url']
                        lines.append("<b>Cloudinary upload OK:</b> <a href='" + url + "' target='_blank'>View image</a>")
                    except Exception as e:
                        lines.append("<b>Cloudinary upload failed:</b> " + str(e))
                else:
                    lines.append("<b>file_bytes is empty after read()</b>")

        return "<br><br>".join(lines) + "<br><br><a href='/test-upload-form'>Try again (files mode)</a> | <a href='/test-upload-form?mode=raw'>Try again (raw mode)</a> | <a href='/'>Back</a>"

    return """
    <html><body style="font-family:sans-serif;padding:40px">
    <h2>Upload Test</h2>
    <p>Mode: """ + mode + """ — <a href='?mode=files'>files mode</a> | <a href='?mode=raw'>raw mode</a></p>
    <form method="POST" enctype="multipart/form-data" action="?mode=""" + mode + """">
        <input type="file" name="testfile" accept="image/*"><br><br>
        <button type="submit">Upload to Cloudinary</button>
    </form>
    </body></html>
    """


@app.route('/run-migration')
@manager_required
def run_migration():
    results = []

    # Ensures any brand-new tables defined as SQLAlchemy models (e.g. the
    # expense_categories / expense_subcategories / expenses / kyo_pays tables)
    # get created. This is a no-op for tables that already exist, so it's safe
    # to run alongside the column-level ALTER TABLE migration below.
    try:
        db.create_all()
        results.append("Ensured all model tables exist (db.create_all).")
    except Exception as e:
        results.append(f"db.create_all() error: {e}")

    with db.engine.connect() as conn:
        from sqlalchemy import text
        for col, col_type, default in [
            ('image_url', 'TEXT', "''"),
            ('flower_image_url', 'TEXT', "''"),
            ('is_paid', 'BOOLEAN', 'FALSE'),
            ('payment_date', 'TEXT', "''"),
            ('delivery_fee', 'TEXT', "''"),
            ('payment_method', 'TEXT', "''"),
            ('kyo_pay_id', 'INTEGER', 'NULL'),
        ]:
            try:
                table = 'order_items' if col in ('image_url', 'flower_image_url') else 'orders'
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type} DEFAULT {default}"))
                conn.commit()
                results.append(f"Added column: {table}.{col}")
            except Exception as e:
                results.append(f"{col}: {str(e).split('ERROR:')[-1].strip()}")
    return "<br>".join(results) + "<br><br><a href='/'>Back to app</a>"

@app.route('/toggle_payment/<int:order_id>', methods=['POST'])
@manager_required
def toggle_payment(order_id):
    order = Order.query.get_or_404(order_id)
    data = request.get_json(silent=True) or {}
    is_paid = bool(data.get('is_paid'))
    custom_date = (data.get('payment_date') or '').strip()
    pm = (data.get('payment_method') or '').strip().lower() if is_paid else ''

    # Paying from a Kyo Pay balance: the chosen entry must exist and still
    # have enough remaining balance to cover this order's total price.
    kyo_pay = None
    if is_paid and pm == 'kyopay':
        try:
            kyo_pay = KyoPay.query.get(int(data.get('kyo_pay_id')))
        except (TypeError, ValueError):
            kyo_pay = None
        if not kyo_pay:
            db.session.remove()
            return jsonify({'success': False, 'error': 'Kyo Pay 记录不存在'}), 400
        used = _kyo_pay_used(kyo_pay.id, exclude_order_id=order.id)
        if (kyo_pay.amount or 0) - used < (order.total_price or 0):
            db.session.remove()
            return jsonify({'success': False, 'error': 'Kyo Pay 余额不足'}), 400

    order.is_paid = is_paid
    order.payment_date = (custom_date or get_myanmar_now().strftime('%Y-%m-%d')) if is_paid else ''
    if 'delivery_fee' in data:
        order.delivery_fee = (data.get('delivery_fee') or '').strip()

    order.payment_method = pm if pm in ('cash', 'kpay', 'other', 'kyopay') else ''
    order.kyo_pay_id = kyo_pay.id if kyo_pay else None

    try:
        db.session.commit()
        return jsonify({
            'success': True,
            'is_paid': order.is_paid,
            'payment_date': order.payment_date,
            'delivery_fee': order.delivery_fee or '',
            'payment_method': order.payment_method or ''
        })
    except Exception as e:
        db.session.rollback()
        print("TOGGLE PAYMENT ERROR:", e)
        return jsonify({'success': False, 'error': 'Update failed'}), 500
    finally:
        db.session.remove()
        
@app.route('/admin/archive', methods=['GET'])
@manager_required
def archive_view():
    cutoff = request.args.get('before', (get_myanmar_now() - timedelta(days=365)).strftime('%Y-%m-%d'))
    count = Order.query.filter(Order.date < cutoff).count()
    return render_template('archive.html', active_page='archive', cutoff=cutoff, count=count)

@app.route('/admin/archive/export')
@manager_required
def archive_export():
    cutoff = request.args.get('before')
    if not cutoff:
        flash("Please choose a cutoff date.", 'error')
        return redirect(url_for('archive_view'))

    orders = (
        Order.query
        .options(joinedload(Order.items))
        .filter(Order.date < cutoff)
        .order_by(Order.date, Order.id)
        .all()
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        'order_id', 'date', 'source', 'customer', 'time', 'address',
        'is_paid', 'payment_date', 'order_total',
        'item_name', 'size', 'item_price', 'remarks', 'image_url', 'flower_image_url'
    ])
    for o in orders:
        if not o.items:
            writer.writerow([o.id, o.date, o.source, o.customer, o.time, o.address,
                              o.is_paid, o.payment_date, o.total_price, '', '', '', '', '', ''])
        for item in o.items:
            writer.writerow([
                o.id, o.date, o.source, o.customer, o.time, o.address,
                o.is_paid, o.payment_date, o.total_price,
                item.item_name, item.size, item.price, item.remarks,
                item.image_url, item.flower_image_url
            ])

    mem = io.BytesIO(('\ufeff' + buf.getvalue()).encode('utf-8'))
    filename = f"Memory_Cake_Archive_before_{cutoff}.csv"
    return send_file(mem, mimetype='text/csv', as_attachment=True, download_name=filename)

@app.route('/admin/archive/delete', methods=['POST'])
@manager_required
def archive_delete():
    cutoff = request.form.get('before')
    confirm_text = request.form.get('confirm_text', '')
    if confirm_text != 'DELETE':
        flash("You must type DELETE to confirm archival deletion.", 'error')
        return redirect(url_for('archive_view', before=cutoff))

    try:
        deleted = Order.query.filter(Order.date < cutoff).delete(synchronize_session=False)
        db.session.commit()
        flash(f"Archived and removed {deleted} orders from before {cutoff}.")
    except Exception as e:
        db.session.rollback()
        print("ARCHIVE DELETE ERROR:", e)
        flash("Archive deletion failed. No data was removed.", 'error')
    finally:
        db.session.remove()

    return redirect(url_for('archive_view'))

@app.route("/spreadsheet")
@manager_required
def spreadsheet():
    rows = []
    orders = Order.query.order_by(
        Order.date.desc()
    ).all()
    for order in orders:
        for item in order.items:
            rows.append({
                "order": order,
                "item": item
            })
    return render_template(
        "spreadsheet.html",
        rows=rows
    )

@app.route("/api/update-cell", methods=["POST"])
@manager_required
def update_cell():

    data = request.json

    table = data["table"]
    id = data["id"]
    field = data["field"]
    value = data["value"]

    if table == "order":
        obj = Order.query.get(id)

    elif table == "item":
        obj = OrderItem.query.get(id)

    else:
        return {
            "success": False,
            "message": "Invalid table"
        }

    if not obj:
        return {
            "success": False,
            "message": "Not found"
        }

    if field == "is_paid":
        value = True if value == "1" else False

    if table == "item" and field == "price":
        try:
            value = int(float(value or 0))
        except (ValueError, TypeError):
            value = 0

    setattr(obj, field, value)

    # Keep the order total in sync (item price edits, source edits, 10% rule)
    if (table == "order" and field == "source") or (table == "item" and field == "price"):
        order = obj if table == "order" else obj.order
        gross = sum(i.price or 0 for i in order.items)
        order.total_price = _apply_source_discount(order.source, gross)

    db.session.commit()

    return {
        "success": True
    }

@app.route('/toggle_delivered/<int:order_id>', methods=['POST'])
@login_required
def toggle_delivered(order_id):
    order = Order.query.get_or_404(order_id)
    data = request.get_json(silent=True) or {}
    is_delivered = bool(data.get('is_delivered'))

    order.is_delivered = is_delivered
    if is_delivered:
        order.is_folded = True  # auto-collapse once delivered, same as the old localStorage behavior

    try:
        db.session.commit()
        return jsonify({'success': True, 'is_delivered': order.is_delivered, 'is_folded': order.is_folded})
    except Exception as e:
        db.session.rollback()
        print("TOGGLE DELIVERED ERROR:", e)
        return jsonify({'success': False, 'error': 'Update failed'}), 500
    finally:
        db.session.remove()


@app.route('/toggle_fold/<int:order_id>', methods=['POST'])
@login_required
def toggle_fold(order_id):
    order = Order.query.get_or_404(order_id)
    data = request.get_json(silent=True) or {}
    order.is_folded = bool(data.get('is_folded'))

    try:
        db.session.commit()
        return jsonify({'success': True, 'is_folded': order.is_folded})
    except Exception as e:
        db.session.rollback()
        print("TOGGLE FOLD ERROR:", e)
        return jsonify({'success': False, 'error': 'Update failed'}), 500
    finally:
        db.session.remove()

def _parse_fee_amount(value):
    """Extract a numeric MMK amount from the free-text delivery_fee field
    (e.g. '15,000', '15000 ks', ''). Non-numeric/blank input safely returns 0."""
    if not value:
        return 0
    digits = ''.join(ch for ch in str(value) if ch.isdigit())
    try:
        return int(digits) if digits else 0
    except ValueError:
        return 0

def _compute_income_rows(selected_month, date_basis):
    """Shared row-building logic for Income Records: every PAID order for a
    selected month, one row per order (order date, first item's cake photo,
    total price, delivery fee, payment date/method), plus running totals.

    Used by the on-page Income view (income_view), the CSV export
    (income_export), and the JSON feed backing the client-side PDF export
    (api_income_data) — so all three can never disagree on which rows or
    totals are shown for a given month/date_basis.

    By default `date_basis='paid'` matches against and sorts by the
    PAYMENT date (order.payment_date), since that's what "income"
    conceptually means (cash landed this month). Pass date_basis='order' to
    switch both the month-filter column and the sort back to order date."""
    if date_basis not in ('paid', 'order'):
        date_basis = 'paid'

    date_col = Order.payment_date if date_basis == 'paid' else Order.date

    orders = (
        Order.query
        .options(joinedload(Order.items))
        .filter(date_col.like(f"{selected_month}%"))
        .filter(Order.is_paid == True)
        .order_by(date_col.desc(), Order.id.desc())
        .all()
    )

    rows = []
    total_cake_price = 0
    total_delivery_fee = 0
    for o in orders:
        fee_amount = _parse_fee_amount(o.delivery_fee)
        total_cake_price += (o.total_price or 0)
        total_delivery_fee += fee_amount

        cake_img = ''
        for it in o.items:
            if it.image_url:
                cake_img = it.image_url
                break

        rows.append({
            'id': o.id,
            'date': o.date,
            'customer': o.customer,
            'cake_img': cake_img,
            'price': o.total_price or 0,
            'delivery_fee': o.delivery_fee or '',
            'delivery_fee_amount': fee_amount,
            'payment_date': o.payment_date or '',
            'payment_method': o.payment_method or '',
        })

    return {
        'rows': rows,
        'total_cake_price': total_cake_price,
        'total_delivery_fee': total_delivery_fee,
        'total_income': total_cake_price + total_delivery_fee,
    }

@app.route('/income')
@manager_required
def income_view():
    db.session.remove()

    selected_month = (request.args.get('month') or '').strip() or get_myanmar_now().strftime('%Y-%m')
    date_basis = (request.args.get('date_basis') or 'paid').strip()
    if date_basis not in ('paid', 'order'):
        date_basis = 'paid'

    data = _compute_income_rows(selected_month, date_basis)

    # Kyo Pay prepayments with balance still left (not part of income, shown separately)
    kyo_pays = _kyo_pay_entries(with_orders=True)
    kyo_total_remaining = sum(k['remaining'] for k in kyo_pays)

    db.session.remove()
    return render_template(
        'income.html', active_page='income',
        selected_month=selected_month, date_basis=date_basis, rows=data['rows'],
        total_income=data['total_income'],
        total_cake_price=data['total_cake_price'],
        total_delivery_fee=data['total_delivery_fee'],
        kyo_pays=kyo_pays, kyo_total_remaining=kyo_total_remaining
    )

@app.route('/income/export')
@manager_required
def income_export():
    """CSV export of the Income Records page: same rows and totals as
    income_view (and api_income_data), scoped to the same month/date_basis
    currently selected on the page."""
    db.session.remove()

    selected_month = (request.args.get('month') or '').strip() or get_myanmar_now().strftime('%Y-%m')
    date_basis = (request.args.get('date_basis') or 'paid').strip()
    if date_basis not in ('paid', 'order'):
        date_basis = 'paid'

    data = _compute_income_rows(selected_month, date_basis)

    buf = io.StringIO()
    writer = csv.writer(buf)

    writer.writerow(['Memory Cake — 收入记录 Income Records'])
    writer.writerow(['Period', selected_month])
    writer.writerow(['Date Basis', 'Payment Date' if date_basis == 'paid' else 'Order Date'])
    writer.writerow([])

    writer.writerow(['Date', 'Customer', 'Price (MMK)', 'Delivery Fee', 'Payment Date', 'Payment Method'])
    for r in data['rows']:
        writer.writerow([
            r['date'], r['customer'], r['price'], r['delivery_fee'],
            r['payment_date'], ('Kyo Pay' if r['payment_method'] == 'kyopay' else r['payment_method'])
        ])
    writer.writerow([])

    writer.writerow(['Total Cake Price (MMK)', data['total_cake_price']])
    writer.writerow(['Total Delivery Fee (MMK)', data['total_delivery_fee']])
    writer.writerow(['Total Income (MMK)', data['total_income']])

    mem = io.BytesIO(('\ufeff' + buf.getvalue()).encode('utf-8'))
    filename = f"Memory_Cake_Income_{selected_month}.csv"
    db.session.remove()
    return send_file(mem, mimetype='text/csv', as_attachment=True, download_name=filename)

@app.route('/api/income_data')
@manager_required
def api_income_data():
    """JSON data feed for the client-side Income PDF export (mirrors how
    /api/export_orders feeds the Daily page's PDF export). Same rows and
    totals as income_view/income_export for the given month/date_basis."""
    db.session.remove()

    selected_month = (request.args.get('month') or '').strip() or get_myanmar_now().strftime('%Y-%m')
    date_basis = (request.args.get('date_basis') or 'paid').strip()
    if date_basis not in ('paid', 'order'):
        date_basis = 'paid'

    data = _compute_income_rows(selected_month, date_basis)

    payload = {
        'month': selected_month,
        'date_basis': date_basis,
        'rows': data['rows'],
        'total_cake_price': data['total_cake_price'],
        'total_delivery_fee': data['total_delivery_fee'],
        'total_income': data['total_income'],
    }
    db.session.remove()
    return jsonify(payload)

# ==========================================
# KYO PAY (paid in advance)
# ==========================================
def _kyo_pay_used(kyo_pay_id, exclude_order_id=None):
    """Total price of paid orders already charged to this Kyo Pay entry."""
    q = db.session.query(db.func.coalesce(db.func.sum(Order.total_price), 0)).filter(
        Order.kyo_pay_id == kyo_pay_id, Order.is_paid == True
    )
    if exclude_order_id:
        q = q.filter(Order.id != exclude_order_id)
    return int(q.scalar() or 0)

def _kyo_pay_entries(with_orders=False):
    """All Kyo Pay entries (newest first) with used / remaining computed in a
    single orders query. With with_orders=True each entry also lists the paid
    orders drawn from it (shown on the Balance page)."""
    rows = (
        db.session.query(Order.kyo_pay_id, Order.id, Order.customer, Order.date, Order.total_price)
        .filter(Order.kyo_pay_id.isnot(None), Order.is_paid == True)
        .order_by(Order.date.desc(), Order.id.desc())
        .all()
    )
    used, linked = {}, {}
    for kp_id, oid, customer, odate, total in rows:
        used[kp_id] = used.get(kp_id, 0) + (total or 0)
        linked.setdefault(kp_id, []).append(
            {'order_id': oid, 'customer': customer, 'date': odate, 'price': total or 0}
        )

    entries = []
    for kp in KyoPay.query.order_by(KyoPay.date.desc(), KyoPay.id.desc()).all():
        u = used.get(kp.id, 0)
        e = {
            'id': kp.id,
            'date': kp.date,
            'source': kp.source,
            'amount': kp.amount or 0,
            'used': u,
            'remaining': (kp.amount or 0) - u,
        }
        if with_orders:
            e['orders'] = linked.get(kp.id, [])
        entries.append(e)
    return entries

def _kyo_redirect(return_qs=None):
    if request.values.get('next') == 'income':
        return redirect(url_for('income_view'))
    return _role_home_redirect(return_qs)

@app.route('/kyo_pay/add', methods=['POST'])
@manager_required
def add_kyo_pay():
    date = request.form.get('date') or get_myanmar_now().strftime('%Y-%m-%d')
    source = (request.form.get('source') or '').strip()
    try:
        amount = int(request.form.get('amount') or 0)
    except (ValueError, TypeError):
        amount = 0

    if not source or amount <= 0:
        flash('请选择来源并输入金额。/ Source and amount are required.', 'error')
    else:
        db.session.add(KyoPay(date=date, source=source, amount=amount))
        db.session.commit()
        flash('Kyo Pay 已记录。/ Kyo Pay recorded.')
    db.session.remove()
    return _kyo_redirect(request.form.get('return_qs', ''))

@app.route('/kyo_pay/edit/<int:kyo_id>', methods=['POST'])
@manager_required
def edit_kyo_pay(kyo_id):
    kp = KyoPay.query.get_or_404(kyo_id)
    source = (request.form.get('source') or '').strip()
    try:
        amount = int(request.form.get('amount') or 0)
    except (ValueError, TypeError):
        amount = 0

    used = _kyo_pay_used(kp.id)
    if not source or amount <= 0:
        flash('请选择来源并输入金额。/ Source and amount are required.', 'error')
    elif amount < used:
        flash(f'金额不能低于已使用的 {used:,} MMK。/ Amount cannot be below what is already used.', 'error')
    else:
        kp.date = request.form.get('date') or kp.date
        kp.source = source
        kp.amount = amount
        db.session.commit()
        flash('Kyo Pay 已更新。/ Kyo Pay updated.')
    db.session.remove()
    return _kyo_redirect(request.form.get('return_qs', ''))

@app.route('/kyo_pay/delete/<int:kyo_id>', methods=['GET', 'POST'])
@manager_required
def delete_kyo_pay(kyo_id):
    kp = KyoPay.query.get_or_404(kyo_id)
    if Order.query.filter(Order.kyo_pay_id == kp.id).count() > 0:
        flash('此 Kyo Pay 已用于订单，无法删除。/ Already used by orders, cannot delete.', 'error')
    else:
        try:
            db.session.delete(kp)
            db.session.commit()
            flash('Kyo Pay 已删除。/ Kyo Pay deleted.')
        except Exception as e:
            db.session.rollback()
            print("DELETE KYO PAY ERROR:", e)
            flash('删除失败，请重试。/ Failed to delete.', 'error')
    db.session.remove()
    return redirect(url_for('income_view'))

@app.route('/api/kyo_pay_list')
@manager_required
def api_kyo_pay_list():
    """Entries that still have balance left — feeds the picker on the order card."""
    db.session.remove()
    entries = [e for e in _kyo_pay_entries() if e['remaining'] > 0]
    db.session.remove()
    return jsonify({'entries': entries})

# ==========================================
# EXPENSES
# ==========================================
def _available_years_for_expenses():
    years = sorted({
        r[0][:4]
        for r in Expense.query.with_entities(Expense.date).distinct().all()
        if r[0] and len(r[0]) >= 4
    }, reverse=True)
    return years or [get_myanmar_now().strftime('%Y')]

def _serialize_categories():
    """Returns (categories_json_ready_list, category_model_objects). Kept
    together so the template can render from the ORM objects (for
    server-rendered bilingual labels) while the same data also ships to
    the page as JSON for the add-expense form's category -> subcategory
    cascading select."""
    cats = ExpenseCategory.query.order_by(ExpenseCategory.name_zh).all()
    serialized = [
        {
            'id': c.id,
            'name_zh': c.name_zh,
            'name_mm': c.name_mm,
            'subcategories': [
                {'id': s.id, 'name_zh': s.name_zh, 'name_mm': s.name_mm}
                for s in c.subcategories
            ]
        }
        for c in cats
    ]
    return serialized, cats

@app.route('/expenses')
@login_required
def expenses_view():
    db.session.remove()

    is_staff = session.get('role') == 'staff'
    default_view = 'day' if is_staff else 'month'
    view_mode, filter_value, selected_day, selected_month, selected_year = _parse_daily_filters(default_view)

    query = Expense.query.options(joinedload(Expense.category), joinedload(Expense.subcategory))
    if view_mode == 'day' and filter_value:
        query = query.filter(Expense.date == filter_value)
    elif view_mode in ('month', 'year') and filter_value:
        query = query.filter(Expense.date.like(f"{filter_value}%"))

    if is_staff:
        query = query.filter(Expense.created_by_role == 'staff')

    expenses = query.order_by(Expense.date.desc(), Expense.id.desc()).all()

    groups = {}
    for e in expenses:
        groups.setdefault(e.date, []).append(e)

    expenses_by_day = []
    for date in sorted(groups.keys(), reverse=True):
        day_exps = groups[date]
        expenses_by_day.append({
            'date': date,
            'date_display': _format_date_display(date),
            'expenses': day_exps,
            'count': len(day_exps),
            'day_total': sum(e.price for e in day_exps),
        })

    total_expenses = len(expenses)
    total_amount = sum(e.price for e in expenses)

    categories_json, categories = _serialize_categories()

    db.session.remove()
    return render_template(
        'expenses.html', active_page='expenses', readonly=is_staff,
        expenses_by_day=expenses_by_day, categories=categories, categories_json=categories_json,
        view_mode=view_mode, selected_day=selected_day, selected_month=selected_month,
        selected_year=selected_year, available_years=_available_years_for_expenses(),
        total_expenses=total_expenses, total_amount=total_amount,
        filter_action=url_for('expenses_view')
    )

@app.route('/expenses/add_category', methods=['POST'])
@manager_required
def add_expense_category():
    name_zh = (request.form.get('name_zh') or '').strip()
    name_mm = (request.form.get('name_mm') or '').strip()
    if name_zh and name_mm:
        db.session.add(ExpenseCategory(name_zh=name_zh, name_mm=name_mm))
        db.session.commit()
        flash('类别已添加。/ Category added.')
    else:
        flash('请填写中文和缅甸文名称。/ Please fill in both languages.', 'error')
    db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/add_subcategory', methods=['POST'])
@manager_required
def add_expense_subcategory():
    category_id = request.form.get('category_id')
    name_zh = (request.form.get('name_zh') or '').strip()
    name_mm = (request.form.get('name_mm') or '').strip()
    category = ExpenseCategory.query.get(category_id) if category_id else None
    if category and name_zh and name_mm:
        db.session.add(ExpenseSubCategory(category_id=category.id, name_zh=name_zh, name_mm=name_mm))
        db.session.commit()
        flash('子类别已添加。/ Sub-category added.')
    else:
        flash('请选择类别并填写中文和缅甸文名称。/ Please choose a category and fill in both languages.', 'error')
    db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/edit_category/<int:category_id>', methods=['POST'])
@manager_required
def edit_expense_category(category_id):
    category = ExpenseCategory.query.get_or_404(category_id)
    name_zh = (request.form.get('name_zh') or '').strip()
    name_mm = (request.form.get('name_mm') or '').strip()
    if name_zh and name_mm:
        category.name_zh = name_zh
        category.name_mm = name_mm
        db.session.commit()
        flash('类别已更新。/ Category updated.')
    else:
        flash('请填写中文和缅甸文名称。/ Please fill in both languages.', 'error')
    db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/delete_category/<int:category_id>', methods=['GET', 'POST'])
@manager_required
def delete_expense_category(category_id):
    """Deletes a category (and, via ORM cascade, its subcategories). Any
    existing Expense rows pointing at this category or its subcategories
    are un-linked first (set to NULL) rather than blocked or cascade-deleted
    — past expense records should survive a category clean-up."""
    category = ExpenseCategory.query.options(joinedload(ExpenseCategory.subcategories)).get_or_404(category_id)
    try:
        sub_ids = [s.id for s in category.subcategories]
        Expense.query.filter(Expense.category_id == category.id).update({'category_id': None}, synchronize_session=False)
        if sub_ids:
            Expense.query.filter(Expense.subcategory_id.in_(sub_ids)).update({'subcategory_id': None}, synchronize_session=False)
        db.session.delete(category)
        db.session.commit()
        flash('类别已删除。/ Category deleted.')
    except Exception as e:
        db.session.rollback()
        print("DELETE EXPENSE CATEGORY ERROR:", e)
        flash('删除失败，请重试。/ Failed to delete category.', 'error')
    finally:
        db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/edit_subcategory/<int:subcategory_id>', methods=['POST'])
@manager_required
def edit_expense_subcategory(subcategory_id):
    sub = ExpenseSubCategory.query.get_or_404(subcategory_id)
    name_zh = (request.form.get('name_zh') or '').strip()
    name_mm = (request.form.get('name_mm') or '').strip()
    if name_zh and name_mm:
        sub.name_zh = name_zh
        sub.name_mm = name_mm
        db.session.commit()
        flash('子类别已更新。/ Sub-category updated.')
    else:
        flash('请填写中文和缅甸文名称。/ Please fill in both languages.', 'error')
    db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/delete_subcategory/<int:subcategory_id>', methods=['GET', 'POST'])
@manager_required
def delete_expense_subcategory(subcategory_id):
    sub = ExpenseSubCategory.query.get_or_404(subcategory_id)
    try:
        Expense.query.filter(Expense.subcategory_id == sub.id).update({'subcategory_id': None}, synchronize_session=False)
        db.session.delete(sub)
        db.session.commit()
        flash('子类别已删除。/ Sub-category deleted.')
    except Exception as e:
        db.session.rollback()
        print("DELETE EXPENSE SUBCATEGORY ERROR:", e)
        flash('删除失败，请重试。/ Failed to delete sub-category.', 'error')
    finally:
        db.session.remove()
    return redirect(url_for('expenses_view'))

@app.route('/expenses/add', methods=['POST'])
@login_required
def add_expense():
    date = request.form.get('date') or get_myanmar_now().strftime('%Y-%m-%d')
    category_id = request.form.get('category_id') or None
    subcategory_id = request.form.get('subcategory_id') or None
    remarks = (request.form.get('remarks') or '').strip()
    try:
        price = int(request.form.get('price') or 0)
    except (ValueError, TypeError):
        price = 0

    expense = Expense(
        date=date,
        category_id=int(category_id) if category_id else None,
        subcategory_id=int(subcategory_id) if subcategory_id else None,
        remarks=remarks,
        price=price,
        created_by_role=session.get('role', '')
    )
    db.session.add(expense)
    db.session.commit()
    db.session.remove()
    flash('支出已记录。/ Expense recorded.')
    if request.form.get('next') == 'home':
        return _role_home_redirect(request.form.get('return_qs', ''))
    return redirect(url_for('expenses_view'))

def _expenses_redirect(return_qs=None):
    """Back to the expenses page, preserving the day/month/year filter."""
    target = url_for('expenses_view')
    qs = (return_qs or '').strip().lstrip('?')
    if qs:
        target = f"{target}?{qs}"
    return redirect(target)

def _can_modify_expense(expense):
    """Managers can change any expense; staff only the ones entered under
    the staff login (which is all the staff Expenses page ever shows)."""
    return _is_manager() or (expense.created_by_role == 'staff')

@app.route('/expenses/edit/<int:expense_id>', methods=['POST'])
@login_required
def edit_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    return_qs = request.form.get('return_qs', '')

    if not _can_modify_expense(expense):
        flash('无权修改此支出记录。/ You cannot edit this expense.', 'error')
        db.session.remove()
        return _expenses_redirect(return_qs)

    try:
        expense.date = request.form.get('date') or expense.date

        category_id = request.form.get('category_id') or None
        subcategory_id = request.form.get('subcategory_id') or None
        category = ExpenseCategory.query.get(int(category_id)) if category_id else None
        sub = ExpenseSubCategory.query.get(int(subcategory_id)) if subcategory_id else None
        # A sub-category only counts if it actually belongs to the chosen category.
        if sub and (not category or sub.category_id != category.id):
            sub = None

        expense.category_id = category.id if category else None
        expense.subcategory_id = sub.id if sub else None
        expense.remarks = (request.form.get('remarks') or '').strip()

        try:
            expense.price = int(request.form.get('price') or 0)
        except (ValueError, TypeError):
            pass  # keep the existing price if the new value is unusable

        db.session.commit()
        flash('支出已更新。/ Expense updated.')
    except Exception as e:
        db.session.rollback()
        print("EDIT EXPENSE ERROR:", e)
        flash('更新失败，请重试。/ Failed to update expense.', 'error')
    finally:
        db.session.remove()

    return _expenses_redirect(return_qs)

@app.route('/expenses/delete/<int:expense_id>', methods=['GET', 'POST'])
@login_required
def delete_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    return_qs = request.values.get('return_qs', '')

    if not _can_modify_expense(expense):
        flash('无权删除此支出记录。/ You cannot delete this expense.', 'error')
        db.session.remove()
        return _expenses_redirect(return_qs)

    try:
        db.session.delete(expense)
        db.session.commit()
        flash('支出记录已删除。/ Expense deleted.')
    except Exception as e:
        db.session.rollback()
        print("DELETE EXPENSE ERROR:", e)
        flash('删除失败，请重试。/ Failed to delete expense.', 'error')
    finally:
        db.session.remove()
    return _expenses_redirect(return_qs)

@app.route('/expense_report')
@manager_required
def expense_report():
    db.session.remove()

    view_mode, filter_value, selected_day, selected_month, selected_year = _parse_daily_filters('month')

    # ---- Revenue: cake price totals only (no delivery fee) ----
    revenue_q = _apply_period_filter(Order.query, Order.date, view_mode, filter_value)
    total_revenue = revenue_q.with_entities(db.func.sum(Order.total_price)).scalar() or 0

    # ---- Delivery fee income collected from orders (same period as revenue) ----
    fee_orders_q = _apply_period_filter(Order.query, Order.date, view_mode, filter_value)
    total_delivery_fee_income = sum(_parse_fee_amount(o.delivery_fee) for o in fee_orders_q.all())
    # ---- Expenses grouped by category -> subcategory ----
    expenses_q = _apply_period_filter(
        Expense.query.options(joinedload(Expense.category), joinedload(Expense.subcategory)),
        Expense.date, view_mode, filter_value
    )
    all_expenses = expenses_q.all()

    car_fee_expenses = [e for e in all_expenses if e.category and e.category.flag == 1]
    expenses = [e for e in all_expenses if not (e.category and e.category.flag == 1)]

    total_car_fee_expense = sum(e.price or 0 for e in car_fee_expenses)
    net_delivery = total_delivery_fee_income - total_car_fee_expense

    total_expenses = sum(e.price or 0 for e in expenses)
    net_profit = total_revenue - total_expenses

    cat_map = {}
    cat_order = []
    for e in expenses:
        if e.category:
            key = f"cat_{e.category.id}"
            name_zh, name_mm = e.category.name_zh, e.category.name_mm
        else:
            key = "uncategorized"
            name_zh, name_mm = "未分类", "အမျိုးအစားမရှိ"
        if key not in cat_map:
            cat_map[key] = {'name_zh': name_zh, 'name_mm': name_mm, 'total': 0, 'subs': {}}
            cat_order.append(key)
        cat_map[key]['total'] += (e.price or 0)

        if e.subcategory:
            skey = f"sub_{e.subcategory.id}"
            sname_zh, sname_mm = e.subcategory.name_zh, e.subcategory.name_mm
        else:
            skey = "uncategorized_sub"
            sname_zh, sname_mm = "未分类子项", "အမျိုးအစားခွဲမရှိ"
        subs = cat_map[key]['subs']
        if skey not in subs:
            subs[skey] = {'name_zh': sname_zh, 'name_mm': sname_mm, 'total': 0}
        subs[skey]['total'] += (e.price or 0)

    category_breakdown = []
    for key in cat_order:
        data = cat_map[key]
        sub_list = sorted(data['subs'].values(), key=lambda s: s['total'], reverse=True)
        category_breakdown.append({
            'name': data['name_zh'],
            'name_mm': data['name_mm'],
            'total': data['total'],
            'percentage': round(data['total'] / total_expenses * 100) if total_expenses else 0,
            'subcategories': [
                {
                    'name': s['name_zh'],
                    'name_mm': s['name_mm'],
                    'total': s['total'],
                    'percentage': round(s['total'] / data['total'] * 100) if data['total'] else 0
                }
                for s in sub_list
            ]
        })
    category_breakdown.sort(key=lambda c: c['total'], reverse=True)

    db.session.remove()
    return render_template(
        'expense_report.html',
        active_page='expense_report',
        view_mode=view_mode,
        selected_day=selected_day,
        selected_month=selected_month,
        selected_year=selected_year,
        available_years=_available_years(),
        total_revenue=total_revenue,
        total_expenses=total_expenses,
        net_profit=net_profit,
        total_delivery_fee_income=total_delivery_fee_income,
        total_car_fee_expense=total_car_fee_expense,
        net_delivery=net_delivery,
        category_breakdown=category_breakdown,
        filter_action=url_for('expense_report')
    )

def _available_years_for_balance():
    date_strs = [r[0] for r in StaffFunding.query.with_entities(StaffFunding.date).distinct().all() if r[0]]
    date_strs += [
        r[0] for r in Expense.query.filter(Expense.created_by_role == 'staff')
        .with_entities(Expense.date).distinct().all() if r[0]
    ]
    years = sorted({d[:4] for d in date_strs if d and len(d) >= 4}, reverse=True)
    return years or [get_myanmar_now().strftime('%Y')]

def _build_balance_ledger():
    """Full history of cash movements, oldest first, with a running
    balance computed cumulatively from the very first entry ever recorded.

    IN  = every StaffFunding row (manager handing cash to staff).
    OUT = every Expense row where created_by_role == 'staff' — i.e. an
    expense entered while logged in as staff, which is the "check" that
    it came out of the cash the manager gave her (an expense entered by
    the manager's own login is assumed to be paid from the manager's own
    money, not staff's cash-on-hand, so it's excluded here)."""
    fundings = StaffFunding.query.order_by(StaffFunding.date.asc(), StaffFunding.id.asc()).all()
    staff_expenses = (
        Expense.query
        .options(joinedload(Expense.category), joinedload(Expense.subcategory))
        .filter(Expense.created_by_role == 'staff')
        .order_by(Expense.date.asc(), Expense.id.asc())
        .all()
    )

    entries = []
    for f in fundings:
        entries.append({
            'kind': 'funding',
            'id': f.id,
            'date': f.date,
            'type': 'in',
            'amount': f.amount or 0,
            'label': f.remarks or '',
            'sort_key': (f.date, 0, f.id),
        })
    for e in staff_expenses:
        entries.append({
            'kind': 'expense',
            'id': e.id,
            'date': e.date,
            'type': 'out',
            'amount': e.price or 0,
            'category_name_zh': e.category.name_zh if e.category else '未分类',
            'category_name_mm': e.category.name_mm if e.category else 'အမျိုးအစားမရှိ',
            'subcategory_name_zh': e.subcategory.name_zh if e.subcategory else '',
            'subcategory_name_mm': e.subcategory.name_mm if e.subcategory else '',
            'remarks': e.remarks or '',
            'sort_key': (e.date, 1, e.id),
        })

    entries.sort(key=lambda x: x['sort_key'])

    running = 0
    for entry in entries:
        running += entry['amount'] if entry['type'] == 'in' else -entry['amount']
        entry['running_balance'] = running

    return entries

def _build_expense_breakdown(view_mode, filter_value):
    """Category -> sub-category expense totals for one day/month/year.
    Car-fee categories (flag == 1) are excluded, same as the Expense Report."""
    q = _apply_period_filter(
        Expense.query.options(joinedload(Expense.category), joinedload(Expense.subcategory)),
        Expense.date, view_mode, filter_value
    )
    all_expenses = q.all()
    total_all = sum(e.price or 0 for e in all_expenses)
    expenses = [e for e in q.all() if not (e.category and e.category.flag == 1)]
    total = sum(e.price or 0 for e in expenses)

    cats = {}
    for e in expenses:
        ckey = e.category.id if e.category else 0
        cname = e.category.name_zh if e.category else '未分类'
        c = cats.setdefault(ckey, {'name': cname, 'total': 0, 'subs': {}})
        c['total'] += e.price or 0
        skey = e.subcategory.id if e.subcategory else 0
        sname = e.subcategory.name_zh if e.subcategory else '未分类子项'
        s = c['subs'].setdefault(skey, {'name': sname, 'total': 0})
        s['total'] += e.price or 0

    breakdown = []
    for c in cats.values():
        subs = sorted(c['subs'].values(), key=lambda s: s['total'], reverse=True)
        # a lone "uncategorised" sub-item isn't a real drill-down
        if len(subs) == 1 and subs[0]['name'] == '未分类子项':
            subs = []
        breakdown.append({
            'name': c['name'],
            'total': c['total'],
            'percentage': round(c['total'] / total * 100, 1) if total else 0,
            'subcategories': subs,
        })
    breakdown.sort(key=lambda c: c['total'], reverse=True)
    return {'total_expenses': total, 'total_all_expenses': total_all,
            'expense_count': len(expenses), 'category_breakdown': breakdown}

@app.route('/api/expense_breakdown')
@manager_required
def api_expense_breakdown():
    db.session.remove()
    view_mode, filter_value, _d, _m, _y = _parse_daily_filters('month')
    payload = {'view': view_mode, 'value': filter_value, **_build_expense_breakdown(view_mode, filter_value)}
    db.session.remove()
    return jsonify(payload)

@app.route('/api/period_summary')
@manager_required
def api_period_summary():
    """Income (paid orders by payment date, cake + delivery fee) and total
    expenses for whatever Daily Records filter is active. Feeds the banner."""
    db.session.remove()

    view = (request.args.get('view') or 'month').strip()
    if view not in ('day', 'month', 'year', 'range'):
        view = 'month'

    now = get_myanmar_now()
    day = (request.args.get('day') or '').strip() or now.strftime('%Y-%m-%d')
    month = (request.args.get('month') or '').strip() or now.strftime('%Y-%m')
    year = (request.args.get('year') or '').strip() or now.strftime('%Y')

    if view == 'range':
        a, b = _parse_range_args((request.args.get('from') or '').strip(),
                                 (request.args.get('to') or '').strip())
        value = f"{a}..{b}"
        label = f"{a} → {b}"
    else:
        value = {'day': day, 'month': month, 'year': year}[view]
        label = value

    paid_q = _apply_period_filter(
        Order.query.filter(Order.is_paid == True),
        Order.payment_date, view, value
    )
    total_income = sum(
        (o.total_price or 0) + _parse_fee_amount(o.delivery_fee)
        for o in paid_q.all()
    )
    total_expenses = _build_expense_breakdown(view, value)['total_all_expenses']

    payload = {
        'label': label,
        'total_income': total_income,
        'total_expenses': total_expenses,
    }
    db.session.remove()
    return jsonify(payload)
    
@app.route('/balance')
@login_required
def balance_view():
    db.session.remove()

    is_staff = session.get('role') == 'staff'
    can_add_funding = is_staff  # only staff needs to log when the manager pays her

    view_mode, filter_value, selected_day, selected_month, selected_year = _parse_daily_filters('month')

    all_entries = _build_balance_ledger()

    total_in_all = sum(e['amount'] for e in all_entries if e['type'] == 'in')
    total_out_all = sum(e['amount'] for e in all_entries if e['type'] == 'out')
    current_balance = total_in_all - total_out_all

    def _matches_period(d):
        if view_mode == 'day':
            return d == filter_value
        return (d or '').startswith(filter_value)

    period_entries = [e for e in all_entries if _matches_period(e['date'])]
    prior_entries = [e for e in all_entries if e['date'] < filter_value]

    starting_balance = prior_entries[-1]['running_balance'] if prior_entries else 0
    ending_balance = period_entries[-1]['running_balance'] if period_entries else starting_balance

    period_in = sum(e['amount'] for e in period_entries if e['type'] == 'in')
    period_out = sum(e['amount'] for e in period_entries if e['type'] == 'out')

    entries_desc = list(reversed(period_entries))  # newest first for display

    # Kyo Pay prepayments — manager only (staff never see payments)
    kyo_pays = _kyo_pay_entries(with_orders=True) if not is_staff else []
    kyo_total_remaining = sum(k['remaining'] for k in kyo_pays)

    db.session.remove()
    return render_template(
        'balance.html', active_page='balance',
        is_staff=is_staff, can_add_funding=can_add_funding,
        view_mode=view_mode, selected_day=selected_day, selected_month=selected_month,
        selected_year=selected_year, available_years=_available_years_for_balance(),
        total_in_all=total_in_all, total_out_all=total_out_all, current_balance=current_balance,
        period_in=period_in, period_out=period_out,
        starting_balance=starting_balance, ending_balance=ending_balance,
        entries=entries_desc,
        kyo_pays=kyo_pays, kyo_total_remaining=kyo_total_remaining,
        filter_action=url_for('balance_view')
    )

@app.route('/balance/add_funding', methods=['POST'])
@login_required
def add_staff_funding():
    date = request.form.get('date') or get_myanmar_now().strftime('%Y-%m-%d')
    try:
        amount = int(request.form.get('amount') or 0)
    except (ValueError, TypeError):
        amount = 0
    remarks = (request.form.get('remarks') or '').strip()

    funding = StaffFunding(date=date, amount=amount, remarks=remarks, recorded_by_role=session.get('role', ''))
    db.session.add(funding)
    db.session.commit()
    db.session.remove()
    flash('款项已记录。/ Funding recorded.')
    return redirect(url_for('balance_view'))

@app.route('/balance/edit_funding/<int:funding_id>', methods=['POST'])
@login_required
def edit_staff_funding(funding_id):
    funding = StaffFunding.query.get_or_404(funding_id)
    funding.date = request.form.get('date') or funding.date
    try:
        funding.amount = int(request.form.get('amount') or 0)
    except (ValueError, TypeError):
        pass
    funding.remarks = (request.form.get('remarks') or '').strip()
    db.session.commit()
    db.session.remove()
    flash('记录已更新。/ Funding updated.')
    return redirect(url_for('balance_view'))

@app.route('/balance/delete_funding/<int:funding_id>', methods=['GET', 'POST'])
@login_required
def delete_staff_funding(funding_id):
    funding = StaffFunding.query.get_or_404(funding_id)
    try:
        db.session.delete(funding)
        db.session.commit()
        flash('记录已删除。/ Funding deleted.')
    except Exception as e:
        db.session.rollback()
        print("DELETE FUNDING ERROR:", e)
        flash('删除失败，请重试。/ Failed to delete.', 'error')
    finally:
        db.session.remove()
    return redirect(url_for('balance_view'))
    
@app.route('/health')
def health():
    return "OK", 200

@app.route('/api/transcribe', methods=['POST'])
@login_required
def api_transcribe():
    """
    Speech-to-text for browsers without working built-in recognition
    (e.g. Huawei / some Android browsers).

    Receives:
        multipart/form-data
        audio=<recorded audio>

    Returns:
        {
            "success": true,
            "text": "Ko Kyaw 六寸蓝莓蛋糕 160000 明天三点半 车费 20000"
        }

    Uses Groq Whisper instead of OpenAI.
    """

    # ---------------------------------------------------------
    # 1. Get Groq API key
    # ---------------------------------------------------------
    api_key = os.environ.get('GROQ_API_KEY', '').strip()

    if not api_key:
        return jsonify({
            'success': False,
            'error': 'GROQ_API_KEY 未设置'
        }), 500

    # ---------------------------------------------------------
    # 2. Get uploaded audio
    # ---------------------------------------------------------
    f = request.files.get('audio')

    if not f:
        return jsonify({
            'success': False,
            'error': '没有收到音频'
        }), 400

    data = f.read()

    if not data:
        return jsonify({
            'success': False,
            'error': '音频为空'
        }), 400

    # Your frontend currently records for max 60 seconds.
    # Groq's documented free-tier file upload limit is 25 MB.
    if len(data) > 25 * 1024 * 1024:
        return jsonify({
            'success': False,
            'error': '录音太长，请说短一点'
        }), 413

    # ---------------------------------------------------------
    # 3. Order-specific prompt
    # ---------------------------------------------------------
    hint = (
        "以下是普通话简体中文的蛋糕订单口述。"
        "订单来源有："
        "Ko Kyaw, "
        "Memory Cake, "
        "Iris, "
        "Ama Gyi, "
        "Ama Nge, "
        "Nawaday Flower Shop, "
        "Khaing Win Kyi。"
        "请保留英文人名、英文店铺名称、数字、价格、尺寸、日期和时间。"
        "不要翻译成英文。"
        "不要添加没有说过的内容。"
        "例如：Ko Kyaw 六寸蓝莓蛋糕 160,000 明天三点半 车费 20000。"
    )

    # ---------------------------------------------------------
    # 4. Send audio to Groq Whisper
    # ---------------------------------------------------------
    try:
        r = requests.post(
            'https://api.groq.com/openai/v1/audio/transcriptions',

            headers={
                'Authorization': f'Bearer {api_key}'
            },

            files={
                'file': (
                    f.filename or 'audio.webm',
                    data,
                    f.mimetype or 'audio/webm'
                )
            },

            data={
                # Fast multilingual Whisper model
                'model': os.environ.get(
                    'STT_MODEL',
                    'whisper-large-v3-turbo'
                ),

                # We expect Mandarin Chinese
                'language': 'zh',

                # Help Whisper recognize your order vocabulary
                'prompt': hint,

                # JSON response: {"text": "..."}
                'response_format': 'json',

                # Deterministic transcription
                'temperature': '0',
            },

            timeout=45,
        )

        # -----------------------------------------------------
        # 5. Handle Groq errors
        # -----------------------------------------------------
        if r.status_code != 200:
            print(
                "TRANSCRIBE ERROR:",
                r.status_code,
                r.text[:500]
            )

            try:
                error_data = r.json()
                groq_error = (
                    error_data.get('error', {}).get('message')
                    or error_data.get('message')
                )
            except Exception:
                groq_error = None

            # Don't expose your API key or unnecessary internals
            if groq_error:
                error_message = f'识别服务错误：{groq_error}'
            else:
                error_message = (
                    f'识别服务返回 {r.status_code}'
                )

            return jsonify({
                'success': False,
                'error': error_message
            }), 502

        # -----------------------------------------------------
        # 6. Extract transcript
        # -----------------------------------------------------
        try:
            result = r.json()
        except Exception:
            print(
                "TRANSCRIBE INVALID JSON:",
                r.text[:500]
            )

            return jsonify({
                'success': False,
                'error': '识别服务返回了无效结果'
            }), 502

        text = (result.get('text') or '').strip()

        # -----------------------------------------------------
        # 7. Ignore empty / prompt-echo responses
        # -----------------------------------------------------
        if (
            not text
            or '以下是普通话简体中文' in text
            or '订单来源有' in text
        ):
            text = ''

        # -----------------------------------------------------
        # 8. Return exactly what your existing order_voice.js
        #    expects
        # -----------------------------------------------------
        return jsonify({
            'success': True,
            'text': text
        })

    except requests.exceptions.Timeout:
        print("TRANSCRIBE TIMEOUT")

        return jsonify({
            'success': False,
            'error': '语音识别超时，请再试一次'
        }), 504

    except requests.exceptions.RequestException as e:
        print("TRANSCRIBE REQUEST EXCEPTION:", e)

        return jsonify({
            'success': False,
            'error': '识别服务连接失败'
        }), 502

    except Exception as e:
        print("TRANSCRIBE EXCEPTION:", e)

        return jsonify({
            'success': False,
            'error': '语音识别失败'
        }), 500
        
if __name__ == '__main__':
    app.run(debug=True, port=5000)
