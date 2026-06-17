import websocket
import json
import pandas as pd
import requests
import threading
import time
import numpy as np

TIMEFRAMES = ['1m', '3m', '5m', '15m', '1h', '4h']
live_market_data = {tf: pd.DataFrame() for tf in TIMEFRAMES}
smc_levels = {tf: {"order_blocks": [], "fvgs": [], "structure_lines": []} for tf in TIMEFRAMES}

def fetch_historical_candles(symbol="BTCUSDT", timeframe="5m", limit=200):
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={timeframe}&limit={limit}"
    try:
        response = requests.get(url, timeout=5)
        data = response.json()
        df = pd.DataFrame(data, columns=[
            'Time', 'Open', 'High', 'Low', 'Close', 'Volume',
            'CloseTime', 'AssetVolume', 'Trades', 'TakerBuyBase', 'TakerBuyQuote', 'Ignore'
        ])
        final_df = pd.DataFrame()
        final_df['Time'] = pd.to_datetime(df['Time'], unit='ms')
        final_df['Open'] = df['Open'].astype(float)
        final_df['High'] = df['High'].astype(float)
        final_df['Low'] = df['Low'].astype(float)
        final_df['Close'] = df['Close'].astype(float)
        final_df['Volume'] = df['Volume'].astype(float)
        return final_df
    except Exception:
        return pd.DataFrame()

def calculate_smc_features(timeframe):
    global live_market_data, smc_levels
    df = live_market_data[timeframe]
    if len(df) < 50: return
        
    raw_obs = []
    raw_fvgs = []
    structure_lines = []
    last_time = df['Time'].iloc[-1]
    
    highs = df['High'].values
    lows = df['Low'].values
    times = df['Time'].values
    closes = df['Close'].values
    opens = df['Open'].values
    volumes = df['Volume'].values

    # 1. SWING HIGH / LOW (PIVOTS)
    window = 5
    df['SH'] = np.nan
    df['SL'] = np.nan
    for i in range(window, len(df) - window):
        if highs[i] == highs[i-window:i+window+1].max(): df.loc[df.index[i], 'SH'] = highs[i]
        if lows[i] == lows[i-window:i+window+1].min(): df.loc[df.index[i], 'SL'] = lows[i]

    last_sh_price, last_sh_time = None, None
    last_sl_price, last_sl_time = None, None
    trend = 0 # 1 = Bullish, -1 = Bearish
    
    # 2. MARKET STRUCTURE ENGINE (BOS & CHOCH)
    for i in range(window, len(df)):
        if not pd.isna(df.iloc[i]['SH']):
            last_sh_price = highs[i]
            last_sh_time = times[i]
        if not pd.isna(df.iloc[i]['SL']):
            last_sl_price = lows[i]
            last_sl_time = times[i]
            
        if last_sh_price and closes[i] > last_sh_price:
            line_type = "BOS (Bullish)" if trend == 1 else "CHoCH (Bullish)"
            structure_lines.append({"type": line_type, "price": last_sh_price, "start_time": last_sh_time, "end_time": last_time})
            trend = 1
            last_sh_price = None
        elif last_sl_price and closes[i] < last_sl_price:
            line_type = "BOS (Bearish)" if trend == -1 else "CHoCH (Bearish)"
            structure_lines.append({"type": line_type, "price": last_sl_price, "start_time": last_sl_time, "end_time": last_time})
            trend = -1
            last_sl_price = None

    # 3. ORDER BLOCKS & FVG CALCULATIONS
    avg_volume = df['Volume'].rolling(window=20).mean().iloc[-1]
    for i in range(2, len(df) - 1):
        # Fair Value Gaps (FVG)
        if highs[i-1] < lows[i+1] and closes[i] > opens[i]:
            raw_fvgs.append({"type": "Bullish FVG", "top": lows[i+1], "bottom": highs[i-1], "start_time": times[i], "status": "FRESH"})
        elif lows[i-1] > highs[i+1] and closes[i] < opens[i]:
            raw_fvgs.append({"type": "Bearish FVG", "top": lows[i-1], "bottom": highs[i+1], "start_time": times[i], "status": "FRESH"})

        # Order Blocks (OB)
        body_size = abs(closes[i] - opens[i])
        prev_range = highs[i-1] - lows[i-1]
        if body_size > prev_range and volumes[i] > (avg_volume * 1.3):
            if closes[i] > opens[i] and closes[i-1] < opens[i-1]:
                raw_obs.append({"type": "Bullish OB", "top": highs[i-1], "bottom": lows[i-1], "start_time": times[i-1], "status": "FRESH"})
            elif closes[i] < opens[i] and closes[i-1] > opens[i-1]:
                raw_obs.append({"type": "Bearish OB", "top": highs[i-1], "bottom": lows[i-1], "start_time": times[i-1], "status": "FRESH"})

    # 4. MITIGATION ENGINE
    for ob in raw_obs:
        try:
            m_idx = df[df['Time'] == ob['start_time']].index[0]
            for j in range(m_idx + 2, len(df)):
                if "Bullish" in ob["type"] and lows[j] <= ob['bottom']:
                    ob['status'] = "MITIGATED"
                    break
                elif "Bearish" in ob["type"] and highs[j] >= ob['top']:
                    ob['status'] = "MITIGATED"
                    break
        except: pass

    for fvg in raw_fvgs:
        try:
            m_idx = df[df['Time'] == fvg['start_time']].index[0]
            for j in range(m_idx + 2, len(df)):
                if "Bullish" in fvg["type"] and lows[j] <= fvg['bottom']:
                    fvg['status'] = "MITIGATED"
                    break
                elif "Bearish" in fvg["type"] and highs[j] >= fvg['top']:
                    fvg['status'] = "MITIGATED"
                    break
        except: pass

    smc_levels[timeframe]["structure_lines"] = structure_lines[-6:]
    smc_levels[timeframe]["order_blocks"] = [x for x in raw_obs if x["status"] == "FRESH"][-4:]
    smc_levels[timeframe]["fvgs"] = [x for x in raw_fvgs if x["status"] == "FRESH"][-4:]

def on_message(ws, message):
    global live_market_data
    try:
        raw_data = json.loads(message)
        if 'k' not in raw_data: return
        candle_info = raw_data['k']
        timeframe = candle_info['i']
        timestamp = pd.to_datetime(candle_info['t'], unit='ms')
        
        new_row = {
            'Time': timestamp, 'Open': float(candle_info['o']), 'High': float(candle_info['h']),
            'Low': float(candle_info['l']), 'Close': float(candle_info['c']), 'Volume': float(candle_info['v'])
        }
        
        df = live_market_data[timeframe]
        if not df.empty and df.iloc[-1]['Time'] == timestamp:
            df.iloc[-1] = new_row
        else:
            df_new = pd.DataFrame([new_row])
            live_market_data[timeframe] = pd.concat([df, df_new], ignore_index=True).iloc[-300:].reset_index(drop=True)
        
        calculate_smc_features(timeframe)
    except: pass

def on_open(ws):
    ws.send(json.dumps({"method": "SUBSCRIBE", "params": [f"btcusdt@kline_{tf}" for tf in TIMEFRAMES], "id": 1}))

def start_stream():
    for tf in TIMEFRAMES:
        history = fetch_historical_candles("BTCUSDT", tf, limit=200)
        if not history.empty:
            live_market_data[tf] = history
            calculate_smc_features(tf)
    websocket.WebSocketApp("wss://stream.binance.com:9443/ws", on_open=on_open, on_message=on_message).run_forever()