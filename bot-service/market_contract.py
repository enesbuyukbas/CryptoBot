"""Market identities shared by persistence and contracts; no I/O on import."""
SPOT = 'spot'
USDT_PERPETUAL = 'usdt_perpetual'
ENTRY_SOURCES = {
    SPOT: 'binance_spot_ticker',
    USDT_PERPETUAL: 'binance_usdt_perpetual_ticker',
}


def require_market(market):
    if not isinstance(market, str) or market not in ENTRY_SOURCES:
        raise ValueError('Unsupported market')
    return market


def run_slot(market, timeframe):
    require_market(market)
    if timeframe not in ('all', '15m', '1h', '4h', '1d'):
        raise ValueError('Invalid summary timeframe')
    # Preserve deployed spot keys, including their scan watermarks.
    return timeframe if market == SPOT else f'{market}:{timeframe}'


def require_spot(contract):
    if contract.get('venue') != 'binance' or contract.get('market') != SPOT:
        raise ValueError('Spot provider cannot process another market')
