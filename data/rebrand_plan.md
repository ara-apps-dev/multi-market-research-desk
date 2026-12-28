# Product rebrand plan

## Approved direction

- User-confirmed project/product name: **Multi-Market Research Desk**
- User-confirmed local app name: **Multi-Market Desk**
- Logo direction: a simple two-source mark with paired candle strokes and a
  shared alignment line; no BTC-only, gold-only, or broker-specific symbol.
- Keep the research-only role visible in the app subtitle and product docs.
- Logo: `dashboard/assets/multi_market_research_desk_mark.png` (1254×1254 PNG
  with alpha), now wired into the dashboard header.

The name is a working proposal, not a trademark or domain clearance. It was
chosen to fit BTC/USD, XAU/USD, future symbols, and the current read-only
research scope. `CandleScope` was considered and rejected because current
search results show existing finance software under that name.

## Change scope after the name is settled

1. Dashboard title, header, accessible name, favicon/logo, and printed server
   name.
2. Launcher filenames and visible prompts.
3. Main README, dashboard/MT5 documentation, product vision, and new app copy.
4. Visible MT5 indicator copyright/description where it is safe to update.
5. Keep backward-compatible aliases for existing command names and paths until
   migration is verified.

## Preserve current operation

- The workspace folder was renamed to `multi-market-research-desk`; both Stage 12
  LaunchAgents and all user launchers were updated to the new absolute path.
- Keep the existing `BTC Research Workspace/tailnet.json` settings path as a
  compatibility location so saved local-access settings are not orphaned.
- Do not change frozen Stage 12 source, protocol, cohort data, symbol, or reports
  as part of branding.
- Keep package/module names and dataset identifiers stable in the first pass;
  brand the app surface and documentation first.
- Keep the old `Buka BTC Workspace.command` as a wrapper to the new launcher.
- Back up every existing implementation file before changing it and verify the
  Stage 12 frozen report after the rebrand.

## Migration status

Completed: dashboard title/header/logo, local server name, root and dashboard
README, MT5 README, indicator copyright strings, legacy root CLI description,
project vision title, and a renamed dashboard launcher with a backward
compatible old-name wrapper. Verified by HTTP: the new page title and header
render, `/logo.png` serves the expected PNG, and the app is running under the
new server header. The Stage 12 report remains valid. No unit suite was run.

The dashboard is still a local web app. Its visible name, launcher, and physical
workspace folder now use the approved Multi-Market branding. Internal service IDs
and frozen project identifiers remain stable.

## Current brand surface inventory

Found user-facing and product identity references in `README.md`,
`dashboard/index.html`, `dashboard/README.md`, `dashboard/server.py`,
`dashboard/__init__.py`, `dashboard/tailnet_access.py`, `main.py`,
`mt5/README_MT5.md`, both MQL5 indicator descriptions, `data/project_vision.md`,
`data/stage10_11a_research.md`, and the test package docstring. Historical
reports, backups, old dataset names, and frozen source identifiers should keep
their original labels for traceability.
