import streamlit as st
import ccxt
import pandas as pd
import plotly.graph_objects as go

st.set_page_config(layout="wide")
st.title("🏛️ Real-Time Institutional SMC Engine (No-Lag Mode)")

# Sidebar
symbol = st.sidebar.selectbox("Select Crypto", ["BTC/USDT", "ETH/USDT"])
window = st.sidebar.slider("Swing Detection Period (Piche ki candles)", min_value=2, max_value=10, value=3)

exchange = ccxt.binance({
    'enableRateLimit': True,
    'options': {'defaultType': 'future'}
})

def fetch_binance_data(symbol, timeframe, limit=200):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=['Timestamp', 'Open', 'High', 'Low', 'Close', 'Volume'])
        df['Timestamp'] = pd.to_datetime(df['Timestamp'], unit='ms')
        df.set_index('Timestamp', inplace=True)
        return df
    except Exception as e:
        return pd.DataFrame()

# Multi-Timeframe Dashboard
st.sidebar.subheader("Multi-Timeframe Trend")
timeframes = {'1D': '1d', '4H': '4h', '1H': '1h', '15M': '15m'}
for tf_name, tf_code in timeframes.items():
    df_tf = fetch_binance_data(symbol, tf_code, limit=20)
    if not df_tf.empty:
        ma = df_tf['Close'].rolling(10).mean().iloc[-1]
        current_close = df_tf['Close'].iloc[-1]
        trend = "🟢 BULLISH" if current_close > ma else "🔴 BEARISH"
        st.sidebar.write(f"**{tf_name}:** {trend}")

# Fetch Live Data
df = fetch_binance_data(symbol, '5m', limit=150)

if not df.empty:
    # 1. FIXED: Immediate Swing Detection (No center=True to prevent lagging)
    df['Swing_High'] = df['High'][(df['High'] == df['High'].rolling(window=window*2+1).max())]
    df['Swing_Low'] = df['Low'][(df['Low'] == df['Low'].rolling(window=window*2+1).min())]
    
    fig = go.Figure(data=[go.Candlestick(
        x=df.index, open=df['Open'], high=df['High'], low=df['Low'], close=df['Close'], name="Candles",
        increasing=dict(line=dict(color='#26a69a'), fillcolor='#26a69a'),
        decreasing=dict(line=dict(color='#ef5350'), fillcolor='#ef5350')
    )])

    # State Machine Variables
    last_sh_val, last_sh_time = None, None
    last_sl_val, last_sl_time = None, None
    current_trend = "BULLISH"
    
    order_blocks = []

    # 2. Real-time Structure & Order Block Mapping
    for i in range(len(df)):
        idx = df.index[i]
        row = df.iloc[i]
        
        if not pd.isna(row['Swing_High']):
            last_sh_val = row['Swing_High']
            last_sh_time = idx
        if not pd.isna(row['Swing_Low']):
            last_sl_val = row['Swing_Low']
            last_sl_time = idx

        # Instant Breakout / Trend Change Execution
        if last_sh_val and row['Close'] > last_sh_val:
            if current_trend == "BEARISH":
                fig.add_shape(type="line", x0=last_sh_time, y0=last_sh_val, x1=idx, y1=last_sh_val,
                              line=dict(color="#00E676", width=2, dash="dashdot"))
                fig.add_annotation(x=idx, y=last_sh_val, text="CHoCH (Bullish)", showarrow=False, yshift=8, font=dict(color="#00E676", size=10))
                current_trend = "BULLISH"
                
                # Setup Instant Demand OB
                ob_low = row['Low'] * 0.9995
                ob_high = last_sh_val
                mitigation_time = df.index[-1]
                is_mitigated = False
                for j in range(i + 1, len(df)):
                    if df['Low'].iloc[j] <= ob_high:
                        mitigation_time = df.index[j]
                        is_mitigated = True
                        break
                order_blocks.append({'type': 'Bullish', 'x0': last_sh_time, 'x1': mitigation_time, 'y0': ob_low, 'y1': ob_high, 'mitigated': is_mitigated})
            else:
                fig.add_shape(type="line", x0=last_sh_time, y0=last_sh_val, x1=idx, y1=last_sh_val,
                              line=dict(color="#29B6F6", width=1.5, dash="dash"))
                fig.add_annotation(x=idx, y=last_sh_val, text="BOS", showarrow=False, yshift=8, font=dict(color="#29B6F6", size=10))
            last_sh_val = None 

        elif last_sl_val and row['Close'] < last_sl_val:
            if current_trend == "BULLISH":
                fig.add_shape(type="line", x0=last_sl_time, y0=last_sl_val, x1=idx, y1=last_sl_val,
                              line=dict(color="#FF1744", width=2, dash="dashdot"))
                fig.add_annotation(x=idx, y=last_sl_val, text="CHoCH (Bearish)", showarrow=False, yshift=-12, font=dict(color="#FF1744", size=10))
                current_trend = "BEARISH"
                
                # Setup Instant Supply OB
                ob_high = row['High'] * 1.0005
                ob_low = last_sl_val
                mitigation_time = df.index[-1]
                is_mitigated = False
                for j in range(i + 1, len(df)):
                    if df['High'].iloc[j] >= ob_low:
                        mitigation_time = df.index[j]
                        is_mitigated = True
                        break
                order_blocks.append({'type': 'Bearish', 'x0': last_sl_time, 'x1': mitigation_time, 'y0': ob_low, 'y1': ob_high, 'mitigated': is_mitigated})
            else:
                fig.add_shape(type="line", x0=last_sl_time, y0=last_sl_val, x1=idx, y1=last_sl_val,
                              line=dict(color="#AB47BC", width=1.5, dash="dash"))
                fig.add_annotation(x=idx, y=last_sl_val, text="BOS", showarrow=False, yshift=-12, font=dict(color="#AB47BC", size=10))
            last_sl_val = None

    # 3. Render Blocks with Strict In-Box Labels
    for ob in order_blocks:
        if ob['type'] == 'Bullish':
            fig.add_shape(type="rect", x0=ob['x0'], y0=ob['y0'], x1=ob['x1'], y1=ob['y1'],
                          fillcolor="rgba(38, 166, 154, 0.08)", line=dict(color="rgba(38, 166, 154, 0.4)", width=1))
            label = "OB (Bullish)" if ob['mitigated'] else "Unmitigated OB"
            fig.add_annotation(x=ob['x0'], y=(ob['y0'] + ob['y1'])/2, text=label, showarrow=False, xanchor="left", xshift=10, font=dict(color="rgba(38, 166, 154, 0.85)", size=9, family="Arial Bold"))
        else:
            fig.add_shape(type="rect", x0=ob['x0'], y0=ob['y0'], x1=ob['x1'], y1=ob['y1'],
                          fillcolor="rgba(41, 182, 246, 0.09)", line=dict(color="rgba(41, 182, 246, 0.4)", width=1))
            label = "OB (Bearish)" if ob['mitigated'] else "Unmitigated OB"
            fig.add_annotation(x=ob['x0'], y=(ob['y0'] + ob['y1'])/2, text=label, showarrow=False, xanchor="left", xshift=10, font=dict(color="rgba(41, 182, 246, 0.85)", size=9, family="Arial Bold"))

    # 4. FIXED REAL-TIME FVG: Direct scanning for big drops (Present Candle Imbalances)
    for i in range(2, len(df)):
        # Bearish Crash FVG (Jo abhi bada down move aaya hai uske liye)
        if df['Low'].iloc[i-2] > df['High'].iloc[i]: 
            fig.add_shape(type="rect", x0=df.index[i-2], y0=df['High'].iloc[i],
                          x1=df.index[i], y1=df['Low'].iloc[i-2],
                          fillcolor="rgba(239, 83, 80, 0.15)", line=dict(color="rgba(239, 83, 80, 0.3)", width=1))
        # Bullish Pump FVG
        elif df['High'].iloc[i-2] < df['Low'].iloc[i]: 
            fig.add_shape(type="rect", x0=df.index[i-2], y0=df['High'].iloc[i-2],
                          x1=df.index[i], y1=df['Low'].iloc[i],
                          fillcolor="rgba(38, 166, 154, 0.15)", line=dict(color="rgba(38, 166, 154, 0.3)", width=1))

    # 5. Peak Markers Labels (HH/LL)
    high_data = df.dropna(subset=['Swing_High'])
    low_data = df.dropna(subset=['Swing_Low'])
    fig.add_trace(go.Scatter(x=high_data.index, y=high_data['High'], mode='text', text="HH", textposition="top center", textfont=dict(color="#26a69a", size=10, family="Arial Black"), name="HH"))
    fig.add_trace(go.Scatter(x=low_data.index, y=low_data['Low'], mode='text', text="LL", textposition="bottom center", textfont=dict(color="#ef5350", size=10, family="Arial Black"), name="LL"))

    # Layout Customization
    fig.update_layout(
        title=f"🚀 Live No-Lag SMC Engine — {symbol}",
        xaxis_rangeslider_visible=False,
        template="plotly_dark",
        height=740,
        margin=dict(l=10, r=10, t=50, b=10),
        yaxis=dict(gridcolor='rgba(255,255,255,0.03)', side='right'),
        xaxis=dict(gridcolor='rgba(255,255,255,0.03)')
    )
    
    st.plotly_chart(fig, use_container_width=True)

if st.button("🔄 Force Live Refresh"):
    st.rerun()