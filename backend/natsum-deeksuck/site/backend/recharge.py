"""Owner-verified WeChat payments with a native idempotent wallet receipt."""
from datetime import date, datetime, timedelta
import hashlib
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import FileResponse
import httpx

from .core import CoreError
from .member_storage import TIERS, entitlement
from .storage import stamp

SHANGHAI = ZoneInfo('Asia/Shanghai')
PLANS = {
    'plus': ('Plus', 99, 1000),
    'pro5x': ('Pro5x', 499, 5000),
    'pro10x': ('Pro10x', 999, 10000),
    'pro50x': ('Pro50x', 2399, 50000),
    'ultra': ('Ultra', 4599, 200000),
}
TRANSACTION = re.compile(r'[0-9]{16,40}\Z')
ASSET_HEADERS = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}


def week_start(day):
    return (day - timedelta(days=day.weekday())).isoformat()


def today():
    return datetime.now(SHANGHAI).date()


def order_view(row, admin=False):
    public = {key: row[key] for key in ('id', 'order_code', 'plan', 'amount_fen', 'credits',
                                       'week_start', 'status', 'created_at', 'credited_at')}
    public['name'] = PLANS[row['plan']][0]
    public['has_transaction'] = bool(row['transaction_ref'])
    if admin:
        public.update(user_id=row['user_id'], transaction_ref=row['transaction_ref'],
                      payment_date=row['payment_date'])
    return public


def register_recharge(app, gateway):
    from .server import body

    store = gateway.store
    asset_dir = gateway.state / 'recharge'

    def ready():
        return (asset_dir / 'wechat-collection.png').is_file()

    def get_order(db, ident, owner=None):
        sql = 'SELECT * FROM recharge_orders WHERE id=?'
        params = [ident]
        if owner is not None:
            sql += ' AND user_id=?'
            params.append(owner)
        order = db.execute(sql, params).fetchone()
        if not order:
            raise CoreError('充值订单不存在', 404, 'recharge_order_not_found')
        return order

    @app.get('/api/recharge')
    async def recharge(request: Request):
        _session, user = await gateway.member(request)
        week = week_start(today())
        with store.db() as db:
            rows = db.execute('SELECT * FROM recharge_orders WHERE user_id=? ORDER BY week_start DESC LIMIT 20',
                              (user['id'],)).fetchall()
            tier = entitlement(db, user['id'])
        return {'enabled': ready(), 'week_start': week, 'time_zone': 'Asia/Shanghai',
                'tier': tier, 'tier_label': TIERS[tier][0],
                'plans': [{'id': ident, 'name': name, 'amount_fen': fen, 'credits': credits,
                           'storage_gib': TIERS[ident][1], 'persona_limit': TIERS[ident][2]}
                          for ident, (name, fen, credits) in PLANS.items()],
                'orders': [order_view(row) for row in rows]}

    @app.post('/api/recharge/orders')
    async def create_order(request: Request):
        _session, user = await gateway.member(request)
        data = await body(request)
        plan = data.get('plan')
        if not isinstance(plan, str) or plan not in PLANS:
            raise CoreError('请选择活动档位', 422, 'invalid_recharge_plan')
        if not ready():
            raise CoreError('微信充值尚未开放', 503, 'recharge_unavailable')
        week = week_start(today())
        _name, fen, credits = PLANS[plan]
        order_id = str(uuid4())
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM recharge_orders WHERE user_id=? AND week_start=?',
                             (user['id'], week)).fetchone()
            if row:
                if row['plan'] == plan:
                    return order_view(row)
                raise CoreError('本周已有充值订单，请继续处理该订单', 409, 'recharge_week_limit')
            db.execute('''INSERT INTO recharge_orders
                (id,user_id,week_start,order_code,plan,amount_fen,credits,status,created_at)
                VALUES (?,?,?,?,?,?,?,'pending',?)''',
                       (order_id, user['id'], week, 'DS-' + order_id.replace('-', '')[:16].upper(),
                        plan, fen, credits, stamp()))
            return order_view(get_order(db, order_id, user['id']))

    @app.get('/api/recharge/orders/{ident}/qr')
    @app.get('/api/recharge/orders/{ident}/poster')
    async def collection_asset(ident: str, request: Request):
        _session, user = await gateway.member(request)
        with store.db() as db:
            row = get_order(db, ident, user['id'])
        if not ready() or row['status'] != 'pending' or row['week_start'] != week_start(today()):
            raise CoreError('此订单当前不可继续扫码', 409, 'recharge_qr_unavailable')
        path = asset_dir / ('wechat-campaign.png' if request.url.path.endswith('/poster') else 'wechat-collection.png')
        if not path.is_file():
            raise CoreError('活动图片暂不可用', 404, 'recharge_asset_unavailable')
        return FileResponse(path, media_type='image/png', headers=ASSET_HEADERS)

    @app.post('/api/recharge/orders/{ident}/submit')
    async def submit_payment(ident: str, request: Request):
        _session, user = await gateway.member(request)
        data = await body(request)
        ref = data.get('transaction_ref')
        if not isinstance(ref, str) or not TRANSACTION.fullmatch(ref.strip()):
            raise CoreError('请填写微信账单里的完整数字交易单号', 422, 'invalid_wechat_transaction')
        ref = ref.strip()
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_order(db, ident, user['id'])
            if row['status'] == 'submitted' and row['transaction_ref'] == ref:
                return order_view(row)
            if row['status'] != 'pending':
                raise CoreError('此订单正在处理或已经入账', 409, 'recharge_order_not_pending')
            db.execute("UPDATE recharge_orders SET status='submitted', transaction_ref=? WHERE id=?", (ref, ident))
            return order_view(get_order(db, ident, user['id']))

    @app.get('/api/admin/recharge')
    async def admin_orders(request: Request):
        await gateway.member(request, admin=True)
        with store.db() as db:
            rows = db.execute('''SELECT * FROM recharge_orders
                ORDER BY CASE status WHEN 'settling' THEN 0 WHEN 'submitted' THEN 1 ELSE 2 END,
                created_at DESC LIMIT 100''').fetchall()
        return {'items': [order_view(row, admin=True) for row in rows]}

    @app.post('/api/admin/recharge/{ident}/review')
    async def review_order(ident: str, request: Request):
        session, admin = await gateway.member(request, admin=True)
        data = await body(request)
        action = data.get('action')
        if action not in ('approve', 'return'):
            raise CoreError('请指定审核操作', 422, 'invalid_recharge_review')
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_order(db, ident)
            if row['status'] == 'credited':
                return order_view(row, admin=True)
            if row['status'] not in ('submitted', 'settling'):
                raise CoreError('订单尚未提交付款流水', 409, 'recharge_not_submitted')
            if action == 'return':
                if row['status'] == 'settling':
                    raise CoreError('请先重试核对原入账结果', 409, 'recharge_unconfirmed')
                db.execute("UPDATE recharge_orders SET status='pending', transaction_ref=NULL WHERE id=?", (ident,))
                return order_view(get_order(db, ident), admin=True)
            if data.get('verified') is not True:
                raise CoreError('请确认已核对微信到账记录', 422, 'recharge_verification_required')
            try:
                paid_on = date.fromisoformat(data.get('payment_date'))
            except (TypeError, ValueError):
                raise CoreError('请填写微信账单显示的付款日期', 422, 'invalid_payment_date') from None
            if week_start(paid_on) != row['week_start'] or paid_on > today() or paid_on < datetime.fromisoformat(
                    row['created_at']).astimezone(SHANGHAI).date():
                raise CoreError('付款日期须在创建订单后的同一自然周内', 422, 'payment_outside_order_week')
            if (type(data.get('amount_fen')) is not int or data['amount_fen'] != row['amount_fen']
                    or data.get('transaction_ref') != row['transaction_ref']):
                raise CoreError('微信到账金额或交易单号与订单不一致', 422, 'recharge_payment_mismatch')
            if row['status'] == 'settling' and row['payment_date'] != paid_on.isoformat():
                raise CoreError('请使用首次核对的付款日期重试', 409, 'recharge_settlement_conflict')
            db.execute("UPDATE recharge_orders SET status='settling', payment_date=?, reviewer_id=? WHERE id=?",
                       (paid_on.isoformat(), admin['id'], ident))
        payload = {'order_id': ident, 'user_id': row['user_id'], 'week_start': row['week_start'],
                   'amount_fen': row['amount_fen'], 'credits': row['credits'],
                   'transaction_hash': hashlib.sha256(('deeksuck-wechat:' + row['transaction_ref']).encode()).hexdigest()}
        try:
            result = await gateway.core.call('POST', '/api/deeksuck/recharge/settle', session, payload=payload)
        except CoreError as exc:
            if exc.code == 'recharge_already_used':
                with store.db() as db:
                    db.execute("UPDATE recharge_orders SET status='submitted', payment_date=NULL WHERE id=? AND status='settling'", (ident,))
                raise CoreError('这笔交易单号或该成员当周额度已用于充值', 409, exc.code) from None
            raise CoreError('入账结果待核对，请使用原订单重试', 503, 'recharge_unconfirmed') from None
        except httpx.HTTPError:
            raise CoreError('入账结果待核对，请使用原订单重试', 503, 'recharge_unconfirmed') from None
        if not isinstance(result, dict) or result.get('credited') is not True or result.get('order_id') != ident:
            raise CoreError('入账结果待核对，请使用原订单重试', 503, 'recharge_unconfirmed')
        with store.db() as db:
            db.execute("UPDATE recharge_orders SET status='credited', credited_at=? WHERE id=? AND status='settling'",
                       (stamp(), ident))
            return order_view(get_order(db, ident), admin=True)
