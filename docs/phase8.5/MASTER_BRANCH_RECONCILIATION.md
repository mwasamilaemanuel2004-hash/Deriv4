# Master branch reconciliation

Generated from the local clone on 2026-12-30. Every number below was read from git, not remembered.

## Branches

| Branch | HEAD | Date | Last commit | backend/app *.py | backend tests *.py | frontend/src files |
| --- | --- | --- | --- | --- | --- | --- |
| `main` | `8203907` | 2026-12-26 | Live orders on Bybit and MT5 via terminal bridge (#11) | 26 | 13 | 10 |
| `phase-7-universal-connectivity` | `7b82420` | 2026-12-29 | docs: phase 7 final report, gap register and verification counts | 37 | 21 | 24 |
| `phase-8-trading-intelligence` | `6d9a59e` | 2026-12-29 | D: binance instrument filters and pre-trade order checks | 43 | 24 | 24 |
| `phase3-quantum-integration` | `ecb4d82` | 2026-12-13 | CI: assert schema 0003 and the quantum routes | 44 | 17 | 11 |
| `phase4-research-validation` | `dcd1f34` | 2026-12-13 | Document the measured candidates for a second adapter | 78 | 34 | 17 |
| `phase4b-quant-research` | `12cc8d4` | 2026-12-15 | Phase 4B-2: verified Coinbase public market data for the crypto divisi | 91 | 44 | 17 |
| `phase4-coinbase-marketdata` | `28c2b3a` | 2026-12-15 | Deriv recovery probe: re-verify B1 with layered evidence, still 520 | 80 | 35 | 17 |
| `phase4-master-reconciliation` | `755b759` | 2026-12-26 | Install the eight missing toolchains, and prove it by executing them | 290 | 140 | 39 |
| `phase4-pr11-integration` | `616efe1` | 2026-12-29 | Add Binance as the second venue, with the same refusal to guess | 301 | 147 | 39 |
| `feature/provider-catalogue-permissions` | `226c10a` | 2026-12-29 | Refresh the live verification evidence | 34 | 17 | 23 |
| `feature/hardening-and-quant` | `2c26e27` | 2026-12-26 | Harden real-money execution and add verifiable quant tooling | 18 | 10 | 10 |
| `feature/live-execution-hardening` | `c307dd2` | 2026-12-26 | Enable opt-in live agent execution, expand tests, rewrite AGENTS.md | 9 | 5 | 5 |
| `feature/live-trading-setup` | `9584011` | 2026-12-26 | Make live trading deployable: readiness checklist, HTTPS port, backups | 19 | 11 | 10 |
| `feature/venue-demo-live` | `1115bcf` | 2026-12-26 | Give every venue a demo and a live environment, with Binance and OANDA | 24 | 13 | 10 |
| `feature/venue-live-bybit-mt5` | `280e806` | 2026-12-26 | Route live orders on Bybit and MT5, and say plainly what the rest need | 26 | 13 | 10 |
| `feature/venue-registry-egress` | `ce3b389` | 2026-12-26 | Add venue registry, egress probe and read-only Binance market data | 21 | 13 | 10 |

## The finding that changes everything: the histories are unrelated

`git merge-base main <branch>` returns nothing for **every** other branch, including `phase-7-universal-connectivity` and `phase-8-trading-intelligence`. These are not divergent lines with a shared base; they are separate roots.

| Branch | merge-base with `main` |
| --- | --- |
| `phase-7-universal-connectivity` | 82039074e60d48472765e55b05cbdbe9a8fe5e88 |
| `phase-8-trading-intelligence` | 82039074e60d48472765e55b05cbdbe9a8fe5e88 |
| `phase3-quantum-integration` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `phase4-research-validation` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `phase4b-quant-research` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `phase4-coinbase-marketdata` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `phase4-master-reconciliation` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `phase4-pr11-integration` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `feature/provider-catalogue-permissions` | 82039074e60d48472765e55b05cbdbe9a8fe5e88 |
| `feature/hardening-and-quant` | ed0d952f12953bc16dd69c81d6b21c31771e960d |
| `feature/live-execution-hardening` | 648fbfef998cec63c99484b33d57e35dd1e88dbb |
| `feature/live-trading-setup` | 985c33e4628f814e1670cf7ae0a7223bfb1f1fe2 |
| `feature/venue-demo-live` | 456b37352bd4403aafec87dee1feb7636ff40331 |
| `feature/venue-live-bybit-mt5` | b812250391f169c70ad61e2fb18c0974cbb2b28d |
| `feature/venue-registry-egress` | 3db2d0c3efeae622eda20e81af19ee6779f4d4e9 |

Consequences, stated plainly:

- `git merge` cannot reconcile them. Any integration is a *synthesis* (port one side into the other, or merge with
  `--allow-unrelated-histories` and resolve every file by hand), and synthesis is an architecture decision that
  needs owner approval.
- Two architectures exist side by side: a compact monolith (`app/main.py` + `app/venue*` adapters, 26–43 modules)
  and a modular service layout (`app/api/*` routers + `app/execution/` + `app/quant/`, 290–301 modules).
- The Phase 4 line is ~10x the code of the Phase 7/8 line. Phase 8 does **not** contain Phase 4, exactly as the
  directive warned.
