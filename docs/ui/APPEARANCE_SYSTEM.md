# Appearance system

The terminal can be restyled without touching market data, risk values or financial
calculations. Appearance is presentation only: it never changes a number, a status or a
decision.

## What exists

| Piece | Location | Status |
| --- | --- | --- |
| Token model, styles, contrast checks | `backend/app/appearance/tokens.py` | Implemented and tested |
| Per-user preference store | `backend/app/appearance/preferences.py` | Implemented and tested |
| HTTP API | `backend/app/api/appearance.py` | Implemented and tested |
| Database table | `app/models.py::AppearancePreference` (`appearance_preferences`) | Implemented, migration `0015` |
| Theme application, CSS variables | `frontend/src/theme.ts` | Implemented and tested |
| Appearance panel | `frontend/src/AppearancePanel.tsx` | Implemented and tested |
| Styling hooks | `frontend/src/styles.css` (`[data-style]`, `[data-mode]`, `[data-motion]`) | Implemented |

## Design styles

Seven styles are defined, each in a light and a dark mode:

| Style | Intent |
| --- | --- |
| `minimal` | The existing Deriv4 look. Flat surfaces, one accent, no decoration. |
| `neumorphism` | Soft extruded surfaces, low-contrast depth, single light source. |
| `claymorphism` | Rounded, matte, pastel depth with generous radii. |
| `skeuomorphism` | Warm, physical materials with pronounced edges and inner shadows. |
| `glassmorphism` | Translucent panels over a blurred backdrop. |
| `spatial` | Depth and layering: elevation shadows, no translucency. |
| `hybrid_adaptive` | Compromise between flat and spatial, tuned for long sessions. |

`minimal` in dark mode is the default, so an existing user sees no change until they pick
something else.

## Semantic tokens

Components never read raw hex values. They read semantic tokens: `background`, `surface`,
`elevated_surface`, `primary`, `secondary`, `accent`, `text_primary`, `text_secondary`,
`border`, `success`, `warning`, `error`, `info`, `neutral`, `buy`, `sell`, `profit`, `loss`,
`risk`, `focus`, `on_accent`.

`on_accent` is the text colour used on an accent fill, so a primary button stays readable in
both modes. Every token is emitted as a CSS custom property (`--color-*`). The older
`--bg`, `--panel`, `--lime`, `--muted` aliases are still written by `applyTheme()` so the
existing stylesheet keeps working during the transition.

## Contrast contract

`style_catalog()` returns every style and mode with a measured contrast report. Text pairs
must reach 4.5:1 and non-text pairs (`focus` against `background`) 3:1. Decorative
`border` pairs are reported but do not fail the check, because a border is not a carrier of
meaning on its own.

The report is exposed by `GET /api/appearance/styles`, and `tests/test_appearance.py` asserts
that no style or mode fails. Adding a style with an unreadable pair therefore fails the
build.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/appearance/styles` | Catalogue with tokens and contrast reports |
| `GET` | `/api/appearance/preferences` | The caller's saved preference, or the default |
| `PUT` | `/api/appearance/preferences` | Save style, mode, motion, density, contrast and colour overrides |
| `DELETE` | `/api/appearance/preferences` | Forget the saved preference and return to the defaults |

`PUT` rejects unknown style names and malformed colours with a `problems` list rather than a
stack trace. Overrides are validated for contrast before they are stored, and a rejected
override does not overwrite the previous preference.

Preferences are per user, isolated by `user_id`, and timestamps are stored in UTC.

## Motion

`reduced_motion` is stored per user and combined with the operating-system setting: if the
OS asks for reduced motion, animations are reduced even when the user has not asked. The
panel writes `data-motion="reduced"` on the root element and the stylesheet collapses
transitions and animations under that attribute.

## Verified behaviour

Measured on the Docker stack (`docker compose up --build`, schema revision `0015`):

- Switching style and mode changes the rendered interface immediately. Dark minimal is
  unchanged from the pre-existing design.
- Saving a preference and reloading the page restores the saved style and mode from the
  server.
- Light mode is readable after the stylesheet was moved onto semantic tokens; before that
  change, light mode left several headings and table cells unreadable.

Screenshots were taken during verification and are not committed.

## Known limits

- Density, contrast mode and animation intensity are stored and applied as attributes, but
  only `contrast=high` and `reduced_motion` have dedicated stylesheet rules so far. The
  remaining combinations fall back to the normal layout.
- Colour overrides are validated against `surface` and `background` only; a user can still
  choose a combination that is readable on a panel but not on a badge.
- The light themes are verified for the dashboard surfaces. Deep research and quantum panels
  use tinted colour families and should be re-checked when new components are added.

## Rollback

Appearance is additive. Reverting the migration drops one table that no other feature reads,
and removing the panel leaves the interface on its built-in defaults. No trading, risk or
market data path depends on it.
