---
name: Fuel Optimization System
colors:
  surface: '#131313'
  surface-dim: '#131313'
  surface-bright: '#393939'
  surface-container-lowest: '#0e0e0e'
  surface-container-low: '#1c1b1b'
  surface-container: '#201f1f'
  surface-container-high: '#2a2a2a'
  surface-container-highest: '#353534'
  on-surface: '#e5e2e1'
  on-surface-variant: '#bbcbb8'
  inverse-surface: '#e5e2e1'
  inverse-on-surface: '#313030'
  outline: '#869583'
  outline-variant: '#3c4a3c'
  surface-tint: '#3ce36a'
  primary: '#3fe56c'
  on-primary: '#003912'
  primary-container: '#00c853'
  on-primary-container: '#004c1b'
  inverse-primary: '#006e2a'
  secondary: '#b0c6ff'
  on-secondary: '#002d6e'
  secondary-container: '#0068ed'
  on-secondary-container: '#f2f3ff'
  tertiary: '#ffbc59'
  on-tertiary: '#452b00'
  tertiary-container: '#eb9d00'
  on-tertiary-container: '#5b3a00'
  error: '#ffb4ab'
  on-error: '#690005'
  error-container: '#93000a'
  on-error-container: '#ffdad6'
  primary-fixed: '#69ff87'
  primary-fixed-dim: '#3ce36a'
  on-primary-fixed: '#002108'
  on-primary-fixed-variant: '#00531e'
  secondary-fixed: '#d9e2ff'
  secondary-fixed-dim: '#b0c6ff'
  on-secondary-fixed: '#001945'
  on-secondary-fixed-variant: '#00429b'
  tertiary-fixed: '#ffddb3'
  tertiary-fixed-dim: '#ffb950'
  on-tertiary-fixed: '#291800'
  on-tertiary-fixed-variant: '#624000'
  background: '#131313'
  on-background: '#e5e2e1'
  surface-variant: '#353534'
typography:
  display-metrics:
    fontFamily: Inter
    fontSize: 48px
    fontWeight: '700'
    lineHeight: '1.1'
    letterSpacing: -0.02em
  headline-lg:
    fontFamily: Inter
    fontSize: 30px
    fontWeight: '600'
    lineHeight: '1.2'
  headline-md:
    fontFamily: Inter
    fontSize: 24px
    fontWeight: '600'
    lineHeight: '1.2'
  body-lg:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: '400'
    lineHeight: '1.6'
  body-sm:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '400'
    lineHeight: '1.5'
  data-tabular:
    fontFamily: Inter
    fontSize: 13px
    fontWeight: '500'
    lineHeight: '1.4'
  label-caps:
    fontFamily: Space Grotesk
    fontSize: 11px
    fontWeight: '700'
    lineHeight: '1'
    letterSpacing: 0.08em
rounded:
  sm: 0.125rem
  DEFAULT: 0.25rem
  md: 0.375rem
  lg: 0.5rem
  xl: 0.75rem
  full: 9999px
spacing:
  base: 4px
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 40px
  grid-columns: '12'
  grid-gutter: 16px
  grid-margin: 24px
---

## Brand & Style

The design system is engineered for precision, speed, and high-stakes decision-making in the logistics and fuel procurement sector. The brand personality is **authoritative, analytical, and hyper-efficient**, mirroring the sophisticated nature of algorithmic price optimization.

The visual style is a blend of **Corporate Modern and Minimalism**, optimized for dark-mode environments to reduce eye strain during long-duration monitoring. It utilizes a "data-first" hierarchy where decorative elements are stripped away in favor of high-contrast metrics and functional clarity. The UI should evoke a sense of "mission control"—where every pixel serves a purpose in the service of cost reduction and route efficiency.

## Colors

The palette is anchored in a deep charcoal environment to allow functional colors to pop with maximum signal strength. 

- **Primary (Petrol Green):** Reserved exclusively for positive financial outcomes, "savings found" indicators, and the primary "Optimize" call to action. 
- **Secondary (Navigation Blue):** Used for logistical elements, including route paths, GPS-related data points, and secondary navigational links.
- **Tertiary (Alert Amber):** Used for market volatility warnings or fuel low-level alerts.
- **Neutrals:** A range of deep greys and charcoals define the architecture. Surfaces use slight value shifts rather than shadows to define hierarchy.

## Typography

The design system utilizes **Inter** for its neutral, highly legible character, specifically leveraging its tabular monospace features for financial data and pricing grids. To inject a high-tech, geometric feel into the utility sections, **Space Grotesk** is used for small labels and "meta" information.

All numeric data in tables must use `tnum` (tabular figures) to ensure columns of fuel prices align perfectly for quick scanning. Letter spacing is slightly tightened for large headlines and opened up for small uppercase labels to maintain readability against dark backgrounds.

## Layout & Spacing

The layout follows a **12-column fluid grid system** designed for widescreen dashboard consumption. For complex data density, a "Compact" mode is favored, utilizing a 4px base unit to allow for maximum information visibility without scrolling.

Dashboards are organized into functional zones: a thin global navigation sidebar, a contextual sub-header for filters, and a main stage comprised of modular widgets. Spacing between widgets is kept tight (16px) to maintain a cohesive "single pane of glass" view, while internal card padding is more generous (24px) to ensure data clusters remain distinct.

## Elevation & Depth

This design system avoids traditional soft shadows in favor of **Tonal Layers and Low-Contrast Outlines**. Depth is communicated through color luminance:
1. **Level 0 (Canvas):** The deepest charcoal (#0A0A0A).
2. **Level 1 (Cards/Widgets):** A slightly lighter charcoal (#1E1E1E) with a subtle 1px border (#333333).
3. **Level 2 (Popovers/Tooltips):** An elevated surface (#2C2C2C) with a crisp, 10% white inner stroke to simulate a "beveled edge" common in high-end hardware interfaces.

Glassmorphism is used sparingly, only for persistent top-level navigation bars to allow the underlying map or data visualizations to remain partially visible, creating a sense of layered depth.

## Shapes

To maintain a professional, utilitarian aesthetic, the design system uses **Soft (0.25rem)** roundedness. This provides enough modern refinement to feel current while retaining the structured, "architectural" feel of a logistics tool. 

- **Standard Buttons & Inputs:** 4px radius.
- **Data Cards:** 8px radius for soft nesting.
- **Active State Indicators:** Sharp 0px left-edge accents on active sidebar items to denote precision.

## Components

### Buttons
- **Primary:** Solid "Petrol Green" with black text. High-contrast, no gradient.
- **Secondary:** Outlined with "Navigation Blue" and 10% blue fill on hover.
- **Tertiary/Ghost:** Monochrome white text with no background; background appears as a subtle grey on hover.

### Data Tables
- **Header:** Sticky headers with #121212 background and "Space Grotesk" labels.
- **Rows:** Zebra-striping is avoided; instead, use a 1px bottom border (#333333). Highlight rows on hover with a faint Petrol Green tint (5% opacity).

### Metrics & Sparklines
- **Primary Metric:** Large Inter font-weight 700.
- **Trend Line:** Micro-sparklines integrated into cards, colored Petrol Green for positive trends and Alert Amber for negative.

### Input Fields
- Dark-filled backgrounds with a bottom-only border that glows "Navigation Blue" when focused. Labels are always visible in "Space Grotesk" small caps above the field.

### Map Elements
- Custom map style with desaturated dark tiles. Routes are rendered in "Navigation Blue" with a 50% glow effect. Optimized fuel stops are marked with a Petrol Green "pulsing" dot.