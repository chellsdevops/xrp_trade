WITH ichimoku_cloud AS (
    SELECT 
        -- Base Price & Candle Data
        p.timestamp,
        p.open,
        p.high,
        p.low,
        p.close,
        p.volume,
        
        -- Indicators
        i.tenkan,
        i.kijun,
        i.senkou_a,
        i.senkou_b,
        i.chikou,
        i.macd_line,
        i.macd_signal,
        i.macd_histogram,
        
        -- Determine Cloud Boundaries
        GREATEST(i.senkou_a, i.senkou_b) AS cloud_top,
        LEAST(i.senkou_a, i.senkou_b)    AS cloud_bottom,
        
        -- Individual Signal Flags
        (p.close > GREATEST(i.senkou_a, i.senkou_b)) AS is_above_cloud,
        (p.close < LEAST(i.senkou_a, i.senkou_b))    AS is_below_cloud,
        (i.macd_line > i.macd_signal)               AS is_macd_buy,
        (i.macd_line < i.macd_signal)               AS is_macd_sell
    FROM xrp_usd_15m p
    INNER JOIN xrp_indicators_15m i 
        ON p.timestamp = i.timestamp
)
SELECT 
    timestamp,
    close AS current_price,
    cloud_top,
    cloud_bottom,
    macd_line,
    macd_signal,
    macd_histogram,
    
    -- Combined Signal Classification
    CASE 
        -- Buy Condition: Price above Ichimoku Cloud AND MACD Line above Signal Line
        WHEN is_above_cloud AND is_macd_buy THEN 'BUY'
        
        -- Sell Condition: Price below Ichimoku Cloud AND MACD Line below Signal Line
        WHEN is_below_cloud AND is_macd_sell THEN 'SELL'
        
        -- Neutral / Consolidation State (Price inside cloud or indicators disagree)
        ELSE 'HOLD'
    END AS trading_signal
FROM ichimoku_cloud
ORDER BY timestamp DESC;