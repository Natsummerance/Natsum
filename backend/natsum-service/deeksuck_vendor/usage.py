"""Bounded, explicit-timezone usage aggregation from the owner's native logs."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone as tz
from decimal import Decimal
import time

from .errors import CoreError


def window(days=30, start=None, end=None, timezone=28800):
    if type(timezone) is not int or timezone % 900 or not -43200 <= timezone <= 50400:
        raise CoreError('时区参数不正确', 422, 'invalid_timezone')
    zone = tz(timedelta(seconds=timezone))
    if start is None and end is None:
        days = max(1, min(31, days))
        midnight = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        start = int((midnight - timedelta(days=days-1)).timestamp())
        end = int((midnight + timedelta(days=1)).timestamp())
    if start is None or end is None or not 0 < start < end or end - start > 31 * 86400:
        raise CoreError('日期范围最多 31 天', 422, 'invalid_date_range')
    if end > time.time() + 86400 + 1:
        raise CoreError('日期范围不能超出明天零点', 422, 'invalid_date_range')
    return start, end, zone


def summary(rows):
    consume = [r for r in rows if int(r.get('type', 2)) == 2]
    inp = sum(int(r.get('prompt_tokens', 0)) for r in consume)
    out = sum(int(r.get('completion_tokens', 0)) for r in consume)
    return {'credits': float(Decimal(sum(int(r.get('quota', 0)) for r in consume)) / 1000),
            'requests': len(consume), 'tokens': inp + out, 'input_tokens': inp,
            'output_tokens': out, 'total_tokens': inp + out}


def aggregate(rows, start, end, zone, key_id=None, truncated=False):
    rows = [r for r in rows if int(r.get('type', 2)) == 2 and
            start <= int(r.get('created_at', 0)) < end and
            (key_id is None or int(r.get('token_id', -1)) == key_id)]
    bucket = 3600 if end - start <= 86400 else 86400
    grouped = defaultdict(list)
    items = []
    for row in rows:
        date = datetime.fromtimestamp(int(row['created_at']), zone)
        bucket_time = date.replace(minute=0, second=0, microsecond=0) if bucket == 3600 else date.replace(hour=0, minute=0, second=0, microsecond=0)
        grouped[int(bucket_time.timestamp())].append(row)
        items.append({'id': row.get('id'), 'created_at': date.isoformat(), 'model': row.get('model_name', ''),
                      'key_name': row.get('token_name', ''), 'credits': float(Decimal(int(row.get('quota', 0))) / 1000),
                      'input_tokens': int(row.get('prompt_tokens', 0)),
                      'output_tokens': int(row.get('completion_tokens', 0)), 'status': 'complete'})
    series = []
    spans_dates = len({datetime.fromtimestamp(at, zone).date() for at in grouped}) > 1
    for at, values in sorted(grouped.items()):
        point = datetime.fromtimestamp(at, zone)
        label = (point.strftime('%m/%d %H:00' if spans_dates else '%H:00') if bucket == 3600 else point.date().isoformat())
        groups = {}
        for mode, field, label_field in [('model', 'model_name', 'model_name'), ('apiKey', 'token_id', 'token_name')]:
            totals, names = defaultdict(int), {}
            for row in values:
                key = str(row.get(field, ''))
                totals[key] += int(row.get('quota', 0))
                names[key] = str(row.get(label_field, '') or '体验页')
            groups[mode] = [{'key': key, 'label': names[key], 'value': format(Decimal(value) / 1000, 'f')}
                            for key, value in sorted(totals.items(), key=lambda pair: pair[1], reverse=True)]
        series.append({'date': label, **summary(values), 'groups': groups})
    return {'summary': summary(rows), 'series': series, 'items': items, 'truncated': truncated,
            'currency': 'Credits', 'bucket': bucket, 'timezone': int(zone.utcoffset(None).total_seconds()),
            'start_timestamp': start, 'end_timestamp': end}
