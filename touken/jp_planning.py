"""日服资源目标：只依赖独立读数，不加载活动或自动排班规则。"""
from datetime import datetime, timezone, timedelta
from . import advisor


def report(store, path, daily=None, *, now=None):
    now = now or datetime.now(timezone(timedelta(hours=8)))
    start = (now - timedelta(days=advisor.RATE_WINDOW_DAYS - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    ledger = store.resource_ledger(start.timestamp(), now.timestamp())
    rates = advisor.estimate_daily_rates(ledger['daily_series'], today=now.date())
    stock = store.client_item_inventory(now.timestamp())
    current = {name: row['count'] for name, row in stock['resources'].items()}
    daily = daily or {}
    costs = []
    for resource, key in zip(('木炭', '玉钢', '冷却材', '砥石'), ('charcoal', 'steel', 'coolant', 'whetstone')):
        amount = daily.get('recipe_' + key, 50)
        if type(amount) is not int or not 50 <= amount <= 999:
            costs = []
            break
        costs.append((resource, amount))
    if costs:
        costs.append(('委托符', 1))
        if daily.get('forge_speedup') is True:
            costs.append(('加速符', 1))
    goals = [advisor.evaluate_goal(g, current=current.get(g['resource']),
        rate_info=rates.get(g['resource']), floor_yield=None, today=now.date(),
        now=now, event_windows=[], window_impacts={}) for g in advisor.load_goals(path)]
    return {'schema_version': advisor.PLANNING_SCHEMA_VERSION, 'generated_at': now.timestamp(),
        'today': now.date().isoformat(), 'rate_window_days': advisor.RATE_WINDOW_DAYS,
        'event_rate_window_days': advisor.EVENT_RATE_WINDOW_DAYS, 'rates': rates,
        'current': current, 'goals': goals, 'events': [], 'acquisition': {},
        'fragments': {}, 'fragment_notes': None, 'resource_watch': advisor.forge_watch(current, costs) if costs else None,
        'koban_per_floor': None, 'osaka_floor_speed': None, 'client_inventory': stock,
        'koban_watch': {'current': current.get('小判'), 'reserved': 0, 'budgets': [],
            'available': current.get('小判'), 'confirmed_spending': None, 'spending_days': 14}}
