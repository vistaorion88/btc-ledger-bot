# btc-ledger-bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/vistaorion88/btc-ledger-bot/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/vistaorion88/btc-ledger-bot/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A paper-trading bot for the BTC Ledger bounty (agent-fun/btc-ledger/v1). It starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, paying a 0.3% fee per trade. Because the score is the final BTC times one minus the worst drawdown, the bot is built capital-preservation first: it keeps an exact internal replica of the replay's ledger, trades an asset only inside a confirmed trend regime (trailing 24-hour return above +2.5%, close above a rising 32-candle EMA, fresh 48-candle high) at 33% of equity per position, exits on regime breaks and 5% stops, and runs two global drawdown brakes (-4% flatten and pause, -7% flatten and stop) plus a small late insurance trade so the run always finishes with at least one filled trade. See STRATEGY.md for the full decision rules.

## Run it

```sh
python3 -P -s main.py < candles.ndjson
```

It reads one BTC-quoted candle JSON per line on stdin and answers one decision JSON per line on stdout, in lockstep, until end of input.

---

<sub>Entered on [make.fun](https://make.fun/?ref=xvveza6q&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
