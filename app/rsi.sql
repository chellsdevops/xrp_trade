WITH RECURSIVE

price_changes AS
(
    SELECT
        timestamp,
        close,
        close - LAG(close) OVER (ORDER BY timestamp) AS price_change
    FROM xrp_usd_15m
),

gains_losses AS
(
    SELECT
        timestamp,
        close,
        COALESCE(GREATEST(price_change, 0), 0) AS gain,
        COALESCE(GREATEST(-price_change, 0), 0) AS loss,
        ROW_NUMBER() OVER (ORDER BY timestamp) AS rn
    FROM price_changes
),

initial_avg AS
(
    SELECT
        timestamp,
        close,
        gain,
        loss,
        rn,

        AVG(gain) OVER (
            ORDER BY timestamp
            ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
        ) AS avg_gain,

        AVG(loss) OVER (
            ORDER BY timestamp
            ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
        ) AS avg_loss

    FROM gains_losses
),

recursive_rsi AS
(
    -- Initial RSI calculation using 14 price changes
    SELECT
        timestamp,
        close,
        rn,
        avg_gain,
        avg_loss
    FROM initial_avg
    WHERE rn = 15

    UNION ALL

    -- Wilder smoothing for subsequent candles
    SELECT
        g.timestamp,
        g.close,
        g.rn,

        (r.avg_gain * 13 + g.gain) / 14.0,

        (r.avg_loss * 13 + g.loss) / 14.0

    FROM recursive_rsi r
    JOIN gains_losses g
        ON g.rn = r.rn + 1
)

SELECT
    timestamp,
    close,

    ROUND(
        (
            CASE
                WHEN avg_loss = 0 AND avg_gain = 0 THEN 50
                WHEN avg_loss = 0 THEN 100
                WHEN avg_gain = 0 THEN 0
                ELSE 100 - (100.0 / (1 + avg_gain / avg_loss))
            END
        )::NUMERIC,
        2
    ) AS rsi_14,

    CASE
        WHEN avg_loss = 0 AND avg_gain = 0 THEN 'NEUTRAL'
        WHEN avg_loss = 0 THEN 'OVERBOUGHT'
        WHEN avg_gain = 0 THEN 'OVERSOLD'
        WHEN avg_gain / avg_loss >= 70.0 / 30.0
            THEN 'OVERBOUGHT'
        WHEN avg_gain / avg_loss <= 30.0 / 70.0
            THEN 'OVERSOLD'
        ELSE 'NORMAL'
    END AS rsi_status

FROM recursive_rsi
ORDER BY timestamp DESC;