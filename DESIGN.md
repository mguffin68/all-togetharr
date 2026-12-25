---
name: All-Togetharr
description: A self-hosted media pipeline read as a station concourse board.
colors:
  blue: "#12306b"
  blue2: "#1b3f86"
  sig: "#ffc80a"
  enamel: "#f4f5f2"
  paper: "#ffffff"
  ink: "#111418"
  mute: "#5a6372"
  rule: "#d5d9df"
  red: "#c8102e"
  green: "#1e7a46"
  brand-muted: "#9fb0d3"
  brand-muted-hover: "#b9c6e2"
typography:
  topbar-title:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 600
    lineHeight: 1
  brand:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    letterSpacing: "0.2px"
  body:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    fontFeature: "tnum"
  nav:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 500
    lineHeight: 1.35
  panel-head:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 700
    letterSpacing: "0.8px"
  control:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 600
  meta:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 500
  flap:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: "24px"
    letterSpacing: "0.6px"
  column-head:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    letterSpacing: "0.6px"
  tag:
    fontFamily: "Barlow, system-ui, sans-serif"
    fontSize: "11px"
    fontWeight: 700
    lineHeight: "20px"
    letterSpacing: "0.4px"
rounded:
  none: "0px"
spacing:
  xs: "6px"
  sm: "8px"
  md: "12px"
  panel: "14px"
  lg: "20px"
  xl: "28px"
  row: "36px"
components:
  button:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.none}"
    padding: "0 14px"
    height: "36px"
  button-hover:
    backgroundColor: "{colors.enamel}"
  button-active:
    backgroundColor: "{colors.rule}"
  button-ghost:
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "0 14px"
    height: "36px"
  button-retry:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "0 10px"
    height: "28px"
  search-field:
    backgroundColor: "{colors.enamel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: "0 12px"
    height: "36px"
  nav-rail:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.brand-muted}"
    width: "232px"
  nav-item:
    textColor: "{colors.brand-muted}"
    typography: "{typography.nav}"
    padding: "9px 20px"
  nav-item-active:
    backgroundColor: "{colors.blue2}"
    textColor: "{colors.paper}"
  panel:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.none}"
  panel-head:
    textColor: "{colors.ink}"
    typography: "{typography.panel-head}"
    height: "36px"
    padding: "0 14px"
  board-head:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.paper}"
    typography: "{typography.panel-head}"
    height: "36px"
    padding: "0 14px"
  flap-scheduled:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.paper}"
    typography: "{typography.flap}"
    height: "24px"
    padding: "0 8px"
  flap-moving:
    backgroundColor: "{colors.sig}"
    textColor: "{colors.blue}"
    typography: "{typography.flap}"
    height: "24px"
    padding: "0 8px"
  flap-available:
    backgroundColor: "{colors.green}"
    textColor: "{colors.paper}"
    typography: "{typography.flap}"
    height: "24px"
    padding: "0 8px"
  flap-failed:
    backgroundColor: "{colors.red}"
    textColor: "{colors.paper}"
    typography: "{typography.flap}"
    height: "24px"
    padding: "0 8px"
  issue-tag:
    backgroundColor: "{colors.red}"
    textColor: "{colors.paper}"
    typography: "{typography.tag}"
    height: "20px"
    padding: "0 6px"
  meter-fill:
    backgroundColor: "{colors.blue}"
    height: "8px"
  meter-fill-hot:
    backgroundColor: "{colors.red}"
    height: "8px"
---

# Design System: All-Togetharr

## Overview

**Creative North Star: "The Concourse Board"**

Every title is a departure, and the interface is the station's departures board: what is moving, where it is in its journey, what failed, what arrived. The system is built from transit signage, not from media-app conventions. A station-blue rail and board header frame an enamel ground; content sits on white panels drawn with single 1px rules; a short palette of signal colours (yellow for in motion, green for arrived, red for failed) does the talking. It deliberately refuses the dark poster-carousel media dashboard and its row of stat cards.

Density is operational. Rows snap to a 36px unit, figures are tabular at every size, and one grotesk (Barlow, self-hosted) carries everything from the rail to the column heads. Hierarchy comes from weight, uppercase tracking and the board-blue fill, not from piling up greys. Corners are square everywhere. The one moving part is the split-flap stage cell, which flips only when a title's stage actually changes.

Dark theme is the board at night: the same composition shifted to blue-black (enamel #0b1a3a, panels #132550), never black with amber. Signal yellow keeps its exact value in both themes.

**Key Characteristics:**
- Station-blue rail and board header; enamel ground; white panels.
- One typeface, Barlow 400/500/600/700, tabular figures everywhere.
- 1px rules in a single colour inside content; square corners; no shadows for depth.
- 36px row unit for panel heads and body rows.
- Split-flap stage cell as the single signature motion.

## Colors

A transit-signage palette: one deep blue structure colour, a neutral enamel-and-paper ground, and three signal colours with fixed meanings.

### Primary
- **Station Blue** (blue): the rail background, the Arrivals board header, scheduled (requested/approved) flaps, the disk meter fill, the poster fallback tile and the light focus ring's outer band. It is the frame of the world.
- **Concourse Blue** (blue2): the rail's hover/active row and the rail's internal divider; also the link hover colour on light panels.

### Secondary
- **Signal Yellow** (sig): titles in motion (searching, downloading, importing flaps, with Station Blue text). The build also uses it on the "AT" brand mark, the 4px current-location bar on the active nav item, and the outer band of the focus ring on blue surfaces and in dark theme. Those four roles are the full list; it appears nowhere else.

### Tertiary
- **Arrival Green** (green): the Available flap and the top bar's "All clear" status.
- **Failure Red** (red): the failed flap, the Issue tag, panel error text, low-disk status and the low-disk meter fill. In dark theme it lifts to #ff5a6e for contrast.

### Neutral
- **Enamel** (enamel): the page ground, the search field fill, and hover fills on buttons.
- **Paper** (paper): panel and top bar surfaces.
- **Ink** (ink): primary text. A 65% (light) / 75% (dark) oklab mix of ink is the secondary text step.
- **Platform Grey** (mute): metadata only: column heads, header `<small>` captions, Progress/From/ETA cells, disk status.
- **Rule** (rule): every 1px line inside content (panel borders, header underlines, row dividers), the pressed button fill, skeletons and the scrollbar thumb.
- **Rail Text** (brand-muted / brand-muted-hover): resting and hovered nav labels on the blue rail.

### Named Rules
**The Fixed Signals Rule.** Yellow means in motion, green means arrived, red means failed or at risk. A signal colour is never used decoratively or for a different meaning.

**The One Yellow Rule.** Signal Yellow is #ffc80a in both themes and is limited to motion flaps, the brand mark, the current-location bar and the focus ring on blue. Text on yellow is always Station Blue.

**The Board At Night Rule.** Dark theme re-maps the same tokens to blue-black (blue #0e1e42, blue2 #162d62, enamel #0b1a3a, paper #132550, ink #f4f5f2, mute #8a9bb8, rule #1e3466). It never uses pure black.

## Typography

**Display Font:** Barlow (with system-ui, sans-serif)
**Body Font:** Barlow
**Label/Mono Font:** Barlow, with `font-variant-numeric: tabular-nums` set on the root

**Character:** One condensed-feeling grotesk read like signage. Weight and uppercase tracking do the work that size changes and extra typefaces would do elsewhere.

### Hierarchy
- **Topbar title** (600, 22px, line-height 1): the page name in the top bar ("Home").
- **Brand** (700, 20px, 0.2px tracking): the wordmark at the head of the rail, beside the yellow "AT" block.
- **Body** (400, 16px, browser default size): table cells and panel copy. Title cells take 600; a year beside a title drops to 400 in Platform Grey.
- **Nav** (500, 15px, 1.35): rail items.
- **Panel head** (700, 14px, uppercase, 0.8px tracking): every panel's name. An inline caption beside it uses 500, 13px, sentence case, no tracking.
- **Control** (600, 14px): buttons. Retry buttons use 600 13px.
- **Flap** (600, 13px, uppercase, 0.6px tracking, 24px line): stage labels.
- **Column head** (600, 12px, uppercase, 0.6px tracking, Platform Grey): table headers.
- **Tag** (700, 11px, uppercase, 0.4px tracking): the Issue tag.

### Named Rules
**The Tabular Everywhere Rule.** Tabular figures are on at the root and never switched off, so counts, sizes and ETAs align in columns.

**The Weight Not Grey Rule.** Hierarchy is carried by weight (600/700), uppercase tracking and the board-blue fill. Platform Grey marks metadata; it is never stacked into extra hierarchy levels.

## Layout

The shell is a two-column grid: a 232px station-blue rail on the left and a main column with a 60px top bar over a scrolling content area. The content area is padded 20px vertically and 28px horizontally. The home view is a two-column grid (flexible main column plus a fixed 360px side column) with 20px gaps between columns and between stacked panels.

Spacing works on a short scale: 6 and 8px inside small parts, 12px for cell and search padding, 14px for panel insets, 20px between panels and around the rail, 28px for the content gutter. Vertical rhythm comes from fixed heights rather than padding. Panel heads, table body rows, disk rows and warning rows are 36px; table column heads are 30px; buttons and the search field are 36px tall.

At 767px and below the rail is removed and opens as a full-height blue sheet from the right (slide-in 0.2s ease-out) behind a "Menu" button. Content padding drops to 16px, the home grid collapses to one column, low-priority table columns hide, the poster row goes from 8 to 4 across, and the disk row's label and status columns narrow.

**The Row Unit Rule.** Panel heads and body rows are 36px tall and text is vertically centred in them. Rows get their height from the unit, not from padding.

## Elevation & Depth

The system is flat. No surface casts a shadow. Depth comes from the tonal steps between enamel ground, white panel and blue rail, and from the 1px rule around each panel. `box-shadow` appears only for two non-elevation jobs: the two-band focus ring and the 4px inset yellow bar on the active nav item.

**The Flat Board Rule.** Panels sit flat on the ground, separated by a 1px Rule border and 20px of space. Nothing lifts on hover.

## Shapes

Every corner is square (0 radius): panels, buttons, the search field, flaps, tags, meters, posters and the scrollbar thumb. Inside content panels every line is 1px in the Rule colour. On the rail, the one divider is 1px Concourse Blue. Posters are cropped to 2:3.

**The Square Corner Rule.** Radius is 0 everywhere. A rounded corner is off-system.

**The One Rule Colour Rule.** Inside content, every border and divider is 1px in the Rule colour. No double rules, heavier separators or second grey.

## Components

### Buttons
Plain, rectangular and quiet; they read as switches on a panel.
- **Shape:** square (0 radius), 36px tall, 14px side padding, 1px Rule border.
- **Default:** Paper fill, Ink text, 600 14px.
- **Hover / Focus / Active:** hover fills with Enamel and darkens the border to Platform Grey; focus-visible draws the two-band ring (2px ground colour, then 2px Station Blue); pressed fills with Rule. Transitions are 0.15s on background, colour and border.
- **Ghost:** transparent with no border at rest; it takes the Enamel fill and Rule border on hover. Used for Sign out, Menu and the theme toggle. The theme toggle is a 36px square with an 18px stroked sun/moon SVG.
- **Retry:** a 28px compact button (600 13px, 10px padding) set inline after an error message.

### Inputs / Fields
- **Style:** the search field is 36px tall with an Enamel fill, a 1px Rule border, square corners and a borderless transparent input inside. A `Ctrl+K` hint sits at the right in a 1px-ruled box (600 12px, Platform Grey). The hint hides on mobile.
- **Focus:** Ctrl/Cmd+K focuses the field.

### Navigation
- **Rail:** Station Blue, 232px, 20px vertical padding. Items are 500 15px Rail Text with 9px × 20px padding. Primary items sit at the top and System/Settings are pushed to the bottom by a spacer.
- **States:** hover takes a Concourse Blue fill with lighter text. Active takes the Concourse Blue fill, Paper text and a 4px Signal Yellow inset bar on the left edge. Disabled items sit at 50% opacity and do not respond. Focus-visible uses the blue/yellow ring.
- **Mobile:** the same items in a full-height blue sheet with an account block (signed-in name, Sign out, theme toggle) under a 1px Concourse Blue divider.

### Cards / Containers (Panels)
- **Corner Style:** square.
- **Background:** Paper, with a 1px Rule border.
- **Shadow Strategy:** none (see Elevation & Depth).
- **Head:** 36px, 14px side padding, panel-head type, 1px Rule underline, optional sentence-case caption right-aligned in Platform Grey.
- **Board variant:** the Arrivals panel's head fills with Station Blue and white text, and its caption goes to Rail Text. This is the board header, reserved for the panel that lists titles in motion.
- **Empty / off states:** 14px inset, 14px Platform Grey copy. A not-yet-available destination is shown as an underlined, inert, secondary-text word. A live link is underlined Station Blue at 600.
- **Error state:** 14px Failure Red copy followed by an inline Retry button.
- **Loading:** Rule-coloured skeleton blocks pulsing between full and 40% opacity over 1.2s; the pulse stops under reduced motion.

### Tables
Fixed layout and full width. Column heads are 30px in column-head type over a 1px rule. Body cells are 36px with 12px side padding, a 1px rule beneath each row, and single-line ellipsis truncation. The title column is 600 with the year inline in 400 Platform Grey. Secondary columns are Platform Grey and are hidden on mobile.

### Split-Flap Stage Cell (signature)
The stage of a title, shown as a departures-board flap: a 24px block, at least 118px wide, with uppercase flap type and a 1px white seam at 14% opacity across its middle. Colour follows the Fixed Signals Rule: Station Blue for requested and approved, Signal Yellow with blue text for searching, downloading and importing, green for available, red for failed ("Import failed").
- **Motion:** when the stage changes on a live row, the label flips in with a rotateX from -90° to 0° over 200ms ease-in-out at 400px perspective. It never flips on first render. Under reduced motion there is no animation. The new stage is announced through a polite live region.

### Issue Row
A warning line inside the Needs attention panel: at least 36px tall, 8px × 14px padding, 500 14px text, led by a red Issue tag (20px, 11px uppercase white on red, square).

### Disk Meter Row
A 36px three-column row: folder label (600), an 8px square meter and a right-aligned free-space figure in 13px Platform Grey. The meter fill is Station Blue (Rail Text in dark theme). Below 10% free, the fill and the figure turn Failure Red. A folder that cannot be reached shows "Not reachable" in red across the row.

### Poster Row
Eight equal 2:3 posters with 12px gaps inside a 14px inset (four across on mobile). Captions are 600 13px, single line and truncated. A missing poster falls back to a Station Blue tile with the title in 11px white.

## Do's and Don'ts

### Do:
- **Do** build every surface from Station Blue structure, Enamel ground and Paper panels, re-mapping the same tokens for dark theme.
- **Do** keep signal colours to their fixed meanings: yellow in motion, green arrived, red failed or at risk.
- **Do** put text on Signal Yellow in Station Blue.
- **Do** snap panel heads and body rows to the 36px unit and centre text vertically in them.
- **Do** carry hierarchy with Barlow weight (600/700) and uppercase tracking (0.6–0.8px) on panel and column heads.
- **Do** keep tabular figures on everywhere.
- **Do** use the two-band focus ring on every interactive element: ground then Station Blue on light surfaces, blue then Signal Yellow on the rail and in dark theme.
- **Do** make every motion stop under `prefers-reduced-motion`.

### Don't:
- **Don't** round corners. Radius is 0 on every element.
- **Don't** add drop shadows or lift panels on hover. Depth is tonal and ruled.
- **Don't** introduce a second typeface or fall back to the system display face for headings.
- **Don't** use pure black or amber for dark theme; the night board is blue-black.
- **Don't** animate the stage flap on load or on anything other than a real stage change.
- **Don't** add a stat-card row or a poster carousel as a dashboard's lead element.
- **Don't** add a second line colour or weight inside content; every rule is 1px Rule.
