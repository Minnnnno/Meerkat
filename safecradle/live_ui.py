"""HTML pieces for the Live view page (status bar, alert banner, count tiles, zone cards, alert and people tables).

Pure functions returning strings, so they can be tested without Streamlit. The page shows them with st.html
and injects CSS once. Replacing an element restarts its CSS animations, so the page rewrites a piece only
when its HTML changes, and these pieces avoid text that ticks every second: they show clock times
("since 10:42:13") rather than running counters. Anything a user typed (zone names) is escaped.
"""
import base64
import json
import time
from pathlib import Path
from html import escape

from .live import OUTSIDE, UNCLEAR, count_roles, zone_summary
from .rooms import ZONE_KINDS, alert_settings

ROLE_LABEL = {"adult": "Adult", "child": "Child", "unknown": "Unsure"}

CSS = """
<style>
/* Meerkat brand layer. Two colour systems: brand chrome (Saffron, Burrow, Dune, Dusk) and detection colours
   (--adult, --child, --unsure, --alert, --ok), which match the boxes drawn on the video and never change.
   Surfaces are mixed from currentColor, so the same CSS works on light and dark themes, in Streamlit and the dashboard. */
.sc-ui { --adult: #2896eb; --child: #ffaa28; --unsure: #969696; --alert: #eb3232; --ok: #21c354;
         --saffron: #EB9423; --burrow: #2D1E14; --dune: #F7EDDF; --dusk: #89618B;
         --card: color-mix(in srgb, currentColor 5%, transparent); --line: color-mix(in srgb, currentColor 14%, transparent);
         --r: 12px; --shadow: 0 1px 2px rgba(45, 30, 20, .06), 0 4px 14px rgba(45, 30, 20, .06);
         --display: "Plus Jakarta Sans", Inter, system-ui, sans-serif;
         font-size: 14px; line-height: 1.45; font-variant-numeric: tabular-nums; }
.sc-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 9px 16px;
             border: 1px solid var(--line); border-radius: 999px; background: var(--card); }
.sc-status .sc-sep { opacity: .3; }
.sc-status .sc-muted, .sc-muted { opacity: .72; }
.sc-live { display: inline-flex; align-items: center; gap: 7px; padding: 2px 10px 2px 8px; border-radius: 999px;
           font-weight: 700; font-size: 12px; letter-spacing: .08em; color: var(--dune); background: var(--burrow); }
.sc-live .sc-dot { color: var(--saffron); }
.sc-live.sc-idle { color: inherit; background: var(--line); }
.sc-live.sc-idle .sc-dot { color: inherit; opacity: .5; }
.sc-dot { width: 9px; height: 9px; border-radius: 50%; background: currentColor; display: inline-block; }
.sc-live:not(.sc-idle) .sc-dot { animation: sc-pulse-s 1.6s ease-out infinite; }
@keyframes sc-pulse-s { 0% { box-shadow: 0 0 0 0 rgba(235, 148, 35, .7); }
                        70% { box-shadow: 0 0 0 8px rgba(235, 148, 35, 0); } 100% { box-shadow: 0 0 0 0 rgba(235, 148, 35, 0); } }
@keyframes sc-pulse { 0% { box-shadow: 0 0 0 0 rgba(235, 50, 50, .6); }
                      70% { box-shadow: 0 0 0 9px rgba(235, 50, 50, 0); } 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, 0); } }

.sc-banner { display: flex; flex-direction: column; gap: 6px; padding: 12px 16px; border-radius: var(--r);
             color: #fff; background: linear-gradient(100deg, #b3261e 0%, #eb3232 55%, #7a1f17 130%);
             box-shadow: var(--shadow);
             animation: sc-slide .35s ease-out, sc-glow 2s ease-in-out .35s infinite; }
.sc-banner .sc-row { display: flex; align-items: center; gap: 10px; font-size: 15px; }
.sc-banner .sc-time { margin-left: auto; opacity: .85; font-size: 13px; white-space: nowrap; }
@keyframes sc-slide { from { opacity: .4; transform: translateY(-8px); } to { opacity: 1; transform: none; } }
@keyframes sc-glow { 0%, 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, .0); }
                     50% { box-shadow: 0 0 20px 2px rgba(235, 50, 50, .5); } }

/* Stat strip: one readout band split by hairlines, tinted from the text colour so it is paper-light on the light theme
   and Burrow on the dark one, with a soft Saffron/Dusk glow and film grain from the brand kit. The detection colour (--c)
   is the short bar under each number. */
.sc-tiles { position: relative; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); margin-bottom: 10px;
            border-radius: 16px; overflow: hidden; isolation: isolate; border: 1px solid var(--line);
            background: radial-gradient(70% 180% at 0% 0%, rgba(235, 148, 35, .16), transparent 70%),
                        radial-gradient(60% 180% at 100% 100%, rgba(137, 97, 139, .16), transparent 70%),
                        color-mix(in srgb, currentColor 4%, transparent); }
.sc-tiles::after { content: ""; position: absolute; inset: 0; z-index: -1; pointer-events: none; opacity: .12;
                   mix-blend-mode: overlay;
                   background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='g'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23g)'/%3E%3C/svg%3E"); }
.sc-tile { position: relative; padding: 16px 20px 14px; min-width: 0; }
.sc-tile + .sc-tile { border-left: 1px solid var(--line); }
.sc-tile .sc-n { font-family: var(--display); font-size: 34px; font-weight: 800; line-height: 1.05; letter-spacing: -.02em; }
.sc-tile .sc-n::after { content: ""; display: block; width: 26px; height: 4px; margin: 9px 0 8px; border-radius: 2px;
                        background: var(--c); }
.sc-tile .sc-of { font-size: 14px; font-weight: 700; opacity: .5; letter-spacing: 0; margin-left: 2px; }
.sc-tile .sc-l { font-size: 11px; font-weight: 600; letter-spacing: .09em; text-transform: uppercase; opacity: .72;
                 line-height: 1.35; overflow-wrap: anywhere; }
.sc-ratio { font-size: 12px; opacity: .7; margin: -2px 0 10px; }

.sc-zones { display: flex; flex-direction: column; gap: 6px; }
.sc-zone { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-radius: var(--r);
           background: var(--card); border: 1px solid var(--line); border-left: 4px solid var(--line);
           transition: background .3s, border-color .3s; }
.sc-zone.sc-busy { border-left-color: var(--dusk); }
.sc-zone.sc-empty { opacity: .55; }
.sc-zone.sc-alerting { border-color: var(--alert); border-left-color: var(--alert); background: rgba(235, 50, 50, .12);
                       animation: sc-zone-pulse 1.4s ease-in-out infinite; }
@keyframes sc-zone-pulse { 0%, 100% { box-shadow: 0 0 0 0 rgba(235, 50, 50, 0); }
                           50% { box-shadow: 0 0 0 4px rgba(235, 50, 50, .3); } }
.sc-zone .sc-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sc-zone .sc-count { margin-left: auto; font-family: var(--display); font-size: 18px; font-weight: 800;
                     min-width: 1.5em; text-align: right; }
.sc-who { display: flex; gap: 3px; }
.sc-zone .sc-limit { font-size: 12px; font-weight: 600; opacity: .6; }
.sc-pip { width: 9px; height: 9px; border-radius: 50%; background: var(--c); box-shadow: 0 0 0 1.5px color-mix(in srgb, currentColor 12%, transparent); }
.sc-kind { font-size: 11px; font-weight: 600; padding: 1px 8px; border-radius: 999px; white-space: nowrap;
           color: var(--alert); border: 1px solid var(--alert); }
.sc-alerting .sc-kind { color: #fff; background: var(--alert); }

.sc-summary { margin: 2px 0 8px; opacity: .8; }
.sc-table { width: 100%; border-collapse: separate; border-spacing: 0; border: 1px solid var(--line);
            border-radius: var(--r); overflow: hidden; }
.sc-table th { text-align: left; font-size: 11px; font-weight: 600; letter-spacing: .05em; text-transform: uppercase;
               opacity: .65; padding: 8px 10px; border-bottom: 1px solid var(--line); background: var(--card); }
.sc-table td { padding: 8px 10px; border-bottom: 1px solid var(--line); }
.sc-table tr:last-child td { border-bottom: 0; }
.sc-table tr:nth-child(odd) td { background: color-mix(in srgb, currentColor 2.5%, transparent); }
.sc-table tr.sc-fresh td { animation: sc-flash 1.2s ease-out; }
@keyframes sc-flash { from { background: rgba(235, 50, 50, .28); } to { background: transparent; } }
.sc-chip { display: inline-block; font-size: 12px; font-weight: 600; padding: 2px 9px; border-radius: 999px;
           color: #111; background: var(--c); }
.sc-ongoing { color: var(--alert); font-weight: 600; display: inline-flex; align-items: center; gap: 6px; }
.sc-ongoing .sc-dot { width: 8px; height: 8px; animation: sc-pulse 1.6s ease-out infinite; }
.sc-est { opacity: .65; font-style: italic; }
.sc-none { opacity: .65; padding: 14px 16px; border: 1px dashed var(--line); border-radius: var(--r); }
.sc-tiles.sc-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
@media (max-width: 640px) { .sc-tiles.sc-4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
                            .sc-tiles.sc-4 .sc-tile:nth-child(3) { border-left: 0; }
                            .sc-tiles.sc-4 .sc-tile:nth-child(n+3) { border-top: 1px solid var(--line); } }
.sc-badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; font-weight: 700;
            letter-spacing: .08em; color: #fff; background: var(--dusk); }
.sc-ev { display: flex; flex-direction: column; gap: 8px; }
.sc-ev .sc-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sc-ev .sc-id { opacity: .55; font-weight: 600; }
.sc-ev .sc-when { opacity: .75; font-size: 13px; }
.sc-type { display: inline-block; font-size: 11px; font-weight: 700; padding: 3px 10px; border-radius: 999px;
           color: #fff; background: var(--c); text-transform: uppercase; letter-spacing: .06em; }
.sc-meter { height: 6px; border-radius: 999px; background: var(--line); overflow: hidden; }
.sc-meter > div { height: 100%; width: var(--w); border-radius: 999px; background: var(--c);
                  animation: sc-grow .8s cubic-bezier(.2, .8, .2, 1); }
@keyframes sc-grow { from { width: 0; } to { width: var(--w); } }
.sc-risk { font-size: 12px; opacity: .75; }
.sc-card { padding: 18px 20px; border-radius: var(--r); border: 1px solid var(--line); background: var(--card); }
.sc-card.sc-good { border-left: 4px solid var(--ok); }
.sc-card ol { margin: 10px 0 0 20px; padding: 0; }
.sc-card li { margin-bottom: 4px; }
.sc-foot { font-size: 12px; opacity: .75; padding: 12px 16px; border-radius: var(--r); border: 1px dashed var(--line); }
.sc-hero { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; padding: 4px 0 6px; }
.sc-hero h1 { font-family: var(--display); font-weight: 800; font-size: clamp(26px, 3vw, 34px); line-height: 1.25;
              letter-spacing: -.01em; margin: 0; padding: 0 0 .1em; overflow: visible; }
.sc-hero p { margin: 4px 0 0; opacity: .72; max-width: 70ch; }
.sc-hero .sc-eyebrow { font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase;
                       color: var(--dusk); margin: 0 0 4px; opacity: 1; }
.sc-step { display: flex; align-items: center; gap: 10px; margin: 18px 0 6px; font-family: var(--display);
           font-weight: 800; font-size: 18px; }
.sc-step .sc-num { display: inline-grid; place-items: center; width: 28px; height: 28px; border-radius: 50%;
                   font-size: 14px; color: var(--burrow); background: var(--saffron); flex: none; }
.sc-step.sc-done .sc-num { color: #fff; background: var(--ok); }
.sc-step .sc-sub { font-family: Inter, system-ui, sans-serif; font-weight: 400; font-size: 13px; opacity: .65; }
.sc-section { display: flex; align-items: baseline; gap: 10px; margin: 6px 0 4px; font-family: var(--display);
              font-weight: 800; font-size: 18px; }
.sc-section .sc-sub { font-family: Inter, system-ui, sans-serif; font-weight: 400; font-size: 13px; opacity: .65; }
.sc-legend { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12px; opacity: .85; margin-top: 4px; }
.sc-legend span { display: inline-flex; align-items: center; gap: 6px; }
.sc-legend i { width: 10px; height: 10px; border-radius: 3px; background: var(--c); display: inline-block; }
@media (prefers-reduced-motion: reduce) { .sc-ui * { animation: none !important; transition: none !important; } }
</style>
"""

# Streamlit pages only (the dashboard links CSS above, not this): what the theme in .streamlit/config.toml can't set.
PAGE_CSS = """
<style>
.block-container { padding-top: 4.25rem; }   /* clear of Streamlit's 60px top bar */
/* Brand rule: text on Saffron is Burrow (6.7:1), never white (2.3:1). */
[data-testid="stBaseButton-primary"]:not(:disabled), [data-testid="stBaseButton-primary"]:not(:disabled) * { color: #2D1E14 !important; }
[data-testid="stBaseButton-primary"] { font-weight: 600; }
[data-testid="stVideo"] video, [data-testid="stImage"] img { border-radius: 12px; }
[data-testid="stSidebarHeader"] img { height: 2.6rem; }
[data-testid="stExpander"] details summary p { font-weight: 600; }
[data-testid="stTab"] p { font-weight: 600; }
/* Saffron is for shapes on light grounds, not text (2:1): selected tab and slider value keep the text colour. */
[data-testid="stTab"][aria-selected="true"],
[data-testid="stSliderThumbValue"], [data-testid="stSliderTickBarMin"], [data-testid="stSliderTickBarMax"] { color: inherit !important; }
/* Wordmark beside the sidebar logo. Drawn as text so it takes the theme's text colour: Burrow on light, Dune on dark. */
/* On the main page the logo sits in a div; on the other pages Streamlit wraps it in a "home" link button. */
[data-testid="stSidebarHeader"] :is(div, button):has(> img) { display: flex; align-items: center; gap: 12px; color: inherit; }
[data-testid="stSidebarHeader"] :is(div, button):has(> img)::after { content: "meerkat"; font-family: "Plus Jakarta Sans", Inter, sans-serif;
    font-weight: 800; font-size: 1.65rem; line-height: 1; letter-spacing: -.035em; white-space: nowrap; color: inherit; }
/* The main page's file is app.py, so Streamlit names it "app" in the page list. */
[data-testid="stSidebarNav"] a:has(> span[label="app"]) > span { display: none; }
[data-testid="stSidebarNav"] a:has(> span[label="app"])::after { content: "Clip review"; line-height: 1.6; padding: 2px 0; font-size: .875rem; white-space: nowrap; overflow: visible; }
[data-testid="stSidebarNav"] a[aria-current="page"]:has(> span[label="app"])::after { font-weight: 600; }
/* Zone list (Room setup, Edit zones): the delete column is narrow, so the bin button drops its side padding to stay visible. */
[class*="st-key-"][class*="_del_"] button { padding: 0 !important; width: 40px !important; min-width: 40px !important;
    height: 40px; justify-content: center; font-size: 18px; }
[class*="st-key-"][class*="_del_"] button p { font-size: 18px; }
/* Lookout card (shown while a clip is analysed). */
.sc-lookout { display: flex; align-items: center; gap: 22px; padding: 16px 22px; border-radius: 16px; border: 1px solid var(--line);
    background: radial-gradient(50% 160% at 0% 50%, rgba(235, 148, 35, .16), transparent 70%), var(--card); }
.sc-scope { position: relative; width: 92px; height: 104px; flex: none; display: flex; align-items: flex-end; justify-content: center; }
.sc-turn { position: relative; height: 96px; transform-origin: 50% 100%; z-index: 1; }
.sc-turn img { height: 96px; display: block; position: relative; z-index: 1; }
.sc-beam { position: absolute; left: 52%; top: 4px; width: 130px; height: 46px; opacity: .9;
    background: linear-gradient(90deg, rgba(235, 148, 35, .55), rgba(235, 148, 35, 0));
    clip-path: polygon(0 42%, 100% 0, 100% 100%, 0 58%); transform-origin: 0 50%; }
.sc-ground { position: absolute; bottom: 0; left: 50%; width: 70px; height: 8px; margin-left: -35px; border-radius: 50%;
    background: color-mix(in srgb, currentColor 14%, transparent); }
.sc-lookout .sc-eyebrow { font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: #89618B; margin: 0 0 2px; }
.sc-lt { font-family: "Plus Jakarta Sans", Inter, sans-serif; font-weight: 800; font-size: 20px; margin-bottom: 2px; }
.sc-dots { display: inline-flex; gap: 4px; margin-left: 6px; vertical-align: middle; }
.sc-dots i { width: 5px; height: 5px; border-radius: 50%; background: #EB9423; }
[data-testid="stProgress"] [role="progressbar"] > div { border-radius: 999px; }
/* Review progress header of the flagged list. */
.sc-rp { display: flex; align-items: center; gap: 14px; margin: 4px 0 2px; }
.sc-rp-title { display: flex; align-items: baseline; gap: 10px; font-family: "Plus Jakarta Sans", Inter, sans-serif; font-weight: 800; font-size: 18px; }
.sc-rp-title .sc-sub { font-family: Inter, sans-serif; font-weight: 400; font-size: 13px; opacity: .65; }
.sc-rp-l { font-size: 13px; opacity: .8; }
.sc-ring { position: relative; width: 52px; height: 52px; flex: none; --sc-rc: #EB9423; }
.sc-ring::before { content: ""; position: absolute; inset: 0; border-radius: 50%; --sc-pp: var(--p);
    background: conic-gradient(var(--sc-rc) calc(var(--sc-pp) * 1%), color-mix(in srgb, currentColor 12%, transparent) 0);
    -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 5px), #000 calc(100% - 4px));
            mask: radial-gradient(farthest-side, transparent calc(100% - 5px), #000 calc(100% - 4px)); }
.sc-ring-c { position: absolute; inset: 0; display: grid; place-items: center; font-family: "Plus Jakarta Sans", Inter, sans-serif; font-size: 16px; }
.sc-ring-c img { height: 30px; }
.sc-rp.sc-complete .sc-ring { --sc-rc: #21c354; }
.sc-rp-done { margin: 8px 0 4px; padding: 10px 14px; border-radius: 12px; font-size: 13px;
    border: 1px solid color-mix(in srgb, #21c354 45%, transparent); background: color-mix(in srgb, #21c354 10%, transparent); }
/* Review choice on each event card: the chosen answer takes its colour. */
[class*="st-key-fb"] [data-testid="stButtonGroup"] { width: 100%; }
[class*="st-key-fb"] button { flex: 1 1 auto; font-weight: 600; padding-left: 8px !important; padding-right: 8px !important; white-space: nowrap; }
/* Brand rule: no Saffron text on Dune, so the selected "To review" keeps the text colour (its Saffron outline stays). */
[class*="st-key-fb"] button:nth-child(1)[aria-checked="true"], [class*="st-key-fb"] button:nth-child(1)[aria-checked="true"] * { color: inherit !important; }
[class*="st-key-fb"] button:nth-child(2)[aria-checked="true"] { background: #21c354 !important; border-color: #21c354 !important; color: #0d2a16 !important; }
[class*="st-key-fb"] button:nth-child(3)[aria-checked="true"] { background: #eb3232 !important; border-color: #eb3232 !important; color: #fff !important; }
[class*="st-key-fb"] button:nth-child(2)[aria-checked="true"] *, [class*="st-key-fb"] button:nth-child(3)[aria-checked="true"] * { color: inherit !important; }
[data-testid="stMetricValue"] { font-family: "Plus Jakarta Sans", Inter, sans-serif; font-weight: 800; }

/* ---------------------------------------------------------------- motion (Streamlit pages only)
   Entrances play once when an element first appears; nothing that updates every frame (Live view panels) animates in.
   Everything here is skipped for people who ask for reduced motion. */
@property --sc-pp { syntax: "\3c number\3e "; inherits: false; initial-value: 0; }
@property --sc-n { syntax: "\\3c integer\\3e ";   /* the integer type, escaped: st.html strips a literal tag */
            inherits: false; initial-value: 0; }
@media (prefers-reduced-motion: no-preference) {
  /* Sidebar logo shakes on hover. */
  [data-testid="stSidebarHeader"] img { transform-origin: 50% 100%; }
  [data-testid="stSidebarHeader"] img:hover { animation: sc-shake .5s ease-in-out; }
  [data-testid="stSidebarHeader"] :is(div, button):has(> img)::after { animation: sc-word .7s cubic-bezier(.2, .8, .2, 1) .45s both; }
  html[data-sc-loaded] [data-testid="stSidebarHeader"] :is(div, button):has(> img)::after { animation: none; }
  @keyframes sc-shake { 20% { transform: rotate(-8deg); } 40% { transform: rotate(7deg); } 60% { transform: rotate(-5deg); }
                        80% { transform: rotate(3deg); } }
  @keyframes sc-word { from { opacity: 0; transform: translateX(-10px); letter-spacing: .1em; filter: blur(4px); }
                       to { opacity: 1; transform: none; letter-spacing: -.035em; filter: none; } }

  /* Page header: eyebrow, title and line rise in turn; a slow Saffron/Dusk glow drifts behind them. */
  .sc-hero { position: relative; isolation: isolate; }
  .sc-hero::before { content: ""; position: absolute; z-index: -1; inset: 0 -4%; pointer-events: none;
      background: radial-gradient(40% 70% at 30% 50%, rgba(235, 148, 35, .2), transparent 70%),
                  radial-gradient(35% 65% at 62% 55%, rgba(137, 97, 139, .18), transparent 70%);
      background-size: 140% 140%; background-repeat: no-repeat;
      -webkit-mask-image: radial-gradient(farthest-side, #000 45%, transparent);
              mask-image: radial-gradient(farthest-side, #000 45%, transparent);
      animation: sc-drift 14s ease-in-out infinite alternate; }
  @keyframes sc-drift { from { background-position: 0% 30%; } to { background-position: 100% 70%; } }
  .sc-hero .sc-eyebrow, .sc-hero h1, .sc-hero p { animation: sc-rise .7s cubic-bezier(.2, .8, .2, 1) both; }
  .sc-hero h1 { animation-delay: .08s; }
  .sc-hero p:not(.sc-eyebrow) { animation-delay: .18s; }
  .sc-section, .sc-step, .sc-legend { animation: sc-rise .6s cubic-bezier(.2, .8, .2, 1) both; }
  @keyframes sc-rise { from { opacity: 0; transform: translateY(14px); filter: blur(3px); } to { opacity: 1; transform: none; filter: none; } }

  /* Status pill: the REVIEW badge catches the light once. */
  .sc-badge { position: relative; overflow: hidden; }
  .sc-badge::after { content: ""; position: absolute; inset: 0; transform: translateX(-120%);
      background: linear-gradient(100deg, transparent 20%, rgba(255, 255, 255, .55) 50%, transparent 80%);
      animation: sc-sheen 1.1s ease-out .5s both; }
  @keyframes sc-sheen { to { transform: translateX(120%); } }

  /* Stat strip (clip review): band rises, stats stagger in, numbers count up, colour bars draw, then a sheen sweeps across. */
  .sc-tiles.sc-4 { animation: sc-rise .7s cubic-bezier(.2, .8, .2, 1) both; }
  .sc-tiles.sc-4::before { content: ""; position: absolute; inset: 0; z-index: 1; pointer-events: none; transform: translateX(-100%);
      background: linear-gradient(105deg, transparent 30%, rgba(255, 250, 243, .35) 50%, transparent 70%);
      animation: sc-sweep 1.4s cubic-bezier(.4, 0, .2, 1) 1.5s both; }
  @keyframes sc-sweep { to { transform: translateX(100%); } }
  .sc-tiles.sc-4 .sc-tile { animation: sc-rise .6s cubic-bezier(.2, .8, .2, 1) both; transition: background .25s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(1) { animation-delay: .15s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(2) { animation-delay: .25s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(3) { animation-delay: .35s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(4) { animation-delay: .45s; }
  .sc-tiles.sc-4 .sc-tile:hover { background: color-mix(in srgb, var(--c) 9%, transparent); }
  .sc-tiles.sc-4 .sc-tile .sc-n::after { transform-origin: left; animation: sc-bar .7s cubic-bezier(.34, 1.56, .64, 1) both; }
  .sc-tiles.sc-4 .sc-tile:nth-child(1) .sc-n::after { animation-delay: .9s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(2) .sc-n::after { animation-delay: 1s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(3) .sc-n::after { animation-delay: 1.1s; }
  .sc-tiles.sc-4 .sc-tile:nth-child(4) .sc-n::after { animation-delay: 1.2s; }
  .sc-tiles.sc-4 .sc-tile:hover .sc-n::after { width: 44px; transition: width .3s cubic-bezier(.34, 1.56, .64, 1); }
  @keyframes sc-bar { from { transform: scaleX(0); } }
  .sc-v[style*="--to"] { --sc-n: var(--to); counter-reset: sc var(--sc-n); font-size: 0;
      animation: sc-count 1.3s cubic-bezier(.16, 1, .3, 1) .25s both; }
  .sc-v[style*="--to"]::before { content: counter(sc); font-size: 34px; }
  @keyframes sc-count { from { --sc-n: 0; } }

  /* Video: fades up, then a Saffron scan line sweeps down it once, as if the camera feed were being read. */
  [data-testid="stElementContainer"]:has(> [data-testid="stVideo"]) { position: relative; overflow: hidden; border-radius: 12px;
      animation: sc-rise .7s cubic-bezier(.2, .8, .2, 1) .2s both; }
  [data-testid="stElementContainer"]:has(> [data-testid="stVideo"])::after { content: ""; position: absolute; left: 0; right: 0;
      top: 0; height: 90px; pointer-events: none; transform: translateY(-100%);
      background: linear-gradient(180deg, transparent, rgba(235, 148, 35, .28) 85%, rgba(235, 148, 35, .9) 98%, transparent);
      animation: sc-scan 1.8s cubic-bezier(.45, 0, .2, 1) .7s both; }
  @keyframes sc-scan { 0% { transform: translateY(-100%); opacity: 1; } 90% { opacity: 1; } 100% { transform: translateY(700px); opacity: 0; } }

  /* Flagged-event cards slide in one after another and lift on hover; their risk meter fills with a bounce. */
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev) { animation: sc-slide-in .6s cubic-bezier(.2, .8, .2, 1) both;
      transition: transform .25s cubic-bezier(.2, .8, .2, 1); }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):nth-child(2) { animation-delay: .35s; }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):nth-child(3) { animation-delay: .45s; }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):nth-child(4) { animation-delay: .55s; }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):nth-child(5) { animation-delay: .65s; }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):nth-child(n+6) { animation-delay: .75s; }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):hover { transform: translateY(-3px); }
  @keyframes sc-slide-in { from { opacity: 0; transform: translateX(24px); } to { opacity: 1; transform: none; } }
  .sc-type { animation: sc-pop .5s cubic-bezier(.34, 1.56, .64, 1) .5s both; }
  @keyframes sc-pop { from { transform: scale(.6); opacity: 0; } }
  [data-testid="stImage"] img { transition: transform .4s cubic-bezier(.2, .8, .2, 1); }
  [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.sc-ev):hover [data-testid="stImage"] img { transform: scale(1.04); }

  /* Room setup: a finished step's tick pops. */
  .sc-step.sc-done .sc-num { animation: sc-pop .55s cubic-bezier(.34, 1.56, .64, 1) both; }

  /* Buttons: lift and glow on hover, press down on click. */
  [data-testid^="stBaseButton"] { transition: transform .18s cubic-bezier(.2, .8, .2, 1), box-shadow .25s, border-color .25s !important; }
  [data-testid^="stBaseButton"]:not(:disabled):hover { transform: translateY(-2px); }
  [data-testid^="stBaseButton"]:not(:disabled):active { transform: translateY(0) scale(.97); }
  [data-testid="stBaseButton-primary"]:not(:disabled):hover { box-shadow: 0 8px 22px -8px rgba(235, 148, 35, .75); }
  [data-testid="stBaseButton-secondary"]:not(:disabled):hover { border-color: #EB9423 !important;
      box-shadow: 0 6px 18px -10px rgba(235, 148, 35, .6); }

  /* Lookout: the meerkat turns to scan one way then the other, its beam sweeping; the dots tick. */
  .sc-turn { animation: sc-look 3.6s cubic-bezier(.65, 0, .35, 1) infinite; }
  @keyframes sc-look { 0%, 38% { transform: scaleX(1); } 50%, 88% { transform: scaleX(-1); } 100% { transform: scaleX(1); } }
  .sc-beam { animation: sc-beam 1.8s ease-in-out infinite alternate; }
  @keyframes sc-beam { from { transform: rotate(-14deg); opacity: .55; } to { transform: rotate(16deg); opacity: 1; } }
  .sc-lookout { animation: sc-rise .5s cubic-bezier(.2, .8, .2, 1) both; }
  .sc-dots i { animation: sc-tick 1.2s ease-in-out infinite; }
  .sc-dots i:nth-child(2) { animation-delay: .2s; }
  .sc-dots i:nth-child(3) { animation-delay: .4s; }
  @keyframes sc-tick { 0%, 60%, 100% { opacity: .25; transform: none; } 30% { opacity: 1; transform: translateY(-3px); } }
  /* Review progress: the ring fills and its count pops each time a decision is made; the all-done note rises. */
  .sc-ring::before { animation: sc-ring .8s cubic-bezier(.2, .8, .2, 1) both; }
  @keyframes sc-ring { from { --sc-pp: 0; } }
  .sc-ring-c { animation: sc-pop .45s cubic-bezier(.34, 1.56, .64, 1) .15s both; }
  .sc-rp-done { animation: sc-rise .6s cubic-bezier(.2, .8, .2, 1) .2s both; }
  [class*="st-key-fb"] button { transition: background .2s, border-color .2s, transform .15s; }
  /* Sidebar pages nudge right on hover. */
  [data-testid="stSidebarNav"] a { transition: transform .2s cubic-bezier(.2, .8, .2, 1); }
  [data-testid="stSidebarNav"] a:hover { transform: translateX(4px); }
}
</style>
"""

ROLE_COLOUR = {"adult": "var(--adult)", "child": "var(--child)", "unknown": "var(--unsure)"}


def clock(wall):
    return time.strftime("%H:%M:%S", time.localtime(wall))


def fmt_secs(s):
    s = int(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


def role_label(p):
    """'Teacher' for someone tagged as the adult by hand, else Adult / Child / Unsure."""
    return "Teacher" if p.get("tagged") and p["role"] == "adult" else ROLE_LABEL.get(p["role"], "Unsure")


def who(p):
    """'Child 3' for a person or an alert; '4 children' / '1 person' for a people-limit alert."""
    if p.get("kind") == "crowd":
        n = p["count"]
        if p.get("alert_for") == "anyone":
            return f"{n} {'person' if n == 1 else 'people'}"
        return f"{n} {'child' if n == 1 else 'children'}"
    return f"{role_label(p)} {p['id']}"


CLIMB_LABEL = "Standing on furniture"
PREP = {"climb": "on", "left": "left"}   # "Child 3 on Table", "Child 3 left Play area"
ACTION_LABEL = {"strike": "Possible strike - review", "push": "Possible push - review",
               "yank": "Possible yank - review", "shake": "Possible shaking - review",
               "facedown": "Possible face down - check", "left": "Left the area"}


def kind_note(a):
    """'out of bounds' / 'watch' / 'limit 3' (too many people) / 'standing on furniture': the kind of an alert,
    in brackets after the zone."""
    if a["kind"] == "crowd":
        return f"limit {a['limit']}"
    if a["kind"] in ACTION_LABEL:
        return ACTION_LABEL[a["kind"]].lower()
    return CLIMB_LABEL.lower() if a["kind"] == "climb" else ZONE_KINDS[a["kind"]].lower()


def cue_note(a):
    """'cued after 3 s, teacher busy' for a Watch alert; '' for other alerts."""
    if a.get("cue_after") is None:
        return ""
    return f"cued after {a['cue_after']:g} s, teacher {'busy' if a['teacher_busy'] else 'free'}"


BUSY_BADGE = (' <span style="background:#e8710a;color:#fff;border-radius:999px;padding:1px 7px;font-weight:700;'
              'font-size:12px">Busy</span>')


def _ui(inner):
    return f'<div class="sc-ui">{inner}</div>'


def status_html(room, source_label, n_people=None, running=True):
    """● LIVE · Room · source · N in view. source_label must never be a stream address (it may hold a password)."""
    live = ('<span class="sc-live"><span class="sc-dot"></span>LIVE</span>' if running
            else '<span class="sc-live sc-idle"><span class="sc-dot"></span>READY</span>')
    parts = [live, f"<b>{escape(room)}</b>", f'<span class="sc-muted">{escape(source_label)}</span>']
    if n_people is not None:
        parts.append(f"{n_people} in view")
    return _ui('<div class="sc-status">' + '<span class="sc-sep">·</span>'.join(parts) + "</div>")


def source_label(source):
    """What to show for a camera source: never a stream address."""
    s = str(source).strip()
    if s.isdigit():
        return f"webcam {s}"
    if "://" in s:
        return "network camera"
    return s.replace("\\", "/").rsplit("/", 1)[-1]


def banner_html(active):
    """One row per alert going on now (oldest first); '' when there are none."""
    if not active:
        return ""
    rows = "".join(
        f'<div class="sc-row">🚨 <span><b>{escape(who(a))}</b> {PREP.get(a["kind"], "in")} <b>{escape(a["zone"])}</b> '
        f'({kind_note(a)}{", " + cue_note(a) if cue_note(a) else ""})</span><span class="sc-time">since {clock(a["wall"])}</span></div>'
        for a in sorted(active, key=lambda a: a["start"]))
    return _ui(f'<div class="sc-banner">{rows}</div>')


# ---------------------------------------------------------------- sound + browser notification
# The only JavaScript in the app (st.html(..., unsafe_allow_javascript=True)). NOTIFY_SETUP runs once per
# browser tab: on the next click anywhere (e.g. Start) it unlocks sound and asks for notification permission,
# since browsers allow both only after a user gesture. notify_html then plays a beep and shows a desktop
# notification per new alert. Notifications need localhost or https; elsewhere only the beep plays.
NOTIFY_SETUP = """<script>
(function () {
  if (window.__safecradle) return;
  var sc = window.__safecradle = {asked: false, audio: null};
  function unlock() {
    try { sc.audio = sc.audio || new (window.AudioContext || window.webkitAudioContext)(); sc.audio.resume(); } catch (e) {}
    try {
      if (!sc.asked && "Notification" in window && Notification.permission === "default") {
        sc.asked = true; Notification.requestPermission();
      }
    } catch (e) {}
  }
  document.addEventListener("pointerdown", unlock, true);
  document.addEventListener("keydown", unlock, true);
  sc.beep = function () {
    try {
      var a = sc.audio; if (!a) return; a.resume();
      [[880, 0], [660, 0.18]].forEach(function (n) {
        var o = a.createOscillator(), g = a.createGain(), t = a.currentTime + n[1];
        o.frequency.value = n[0]; o.connect(g); g.connect(a.destination);
        g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.16); o.start(t); o.stop(t + 0.17);
      });
    } catch (e) {}
  };
  sc.notify = function (title, body, tag) {
    try {
      if ("Notification" in window && Notification.permission === "granted")
        new Notification(title, {body: body, tag: tag});
    } catch (e) {}
  };
})();
</script>"""


def _js(value):
    """A value as a JavaScript literal that cannot end the <script> element (zone names are user text)."""
    return (json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def notify_message(a):
    """(title, body, tag) for one alert: 'Meerkat: Out of bounds', 'Child 3 in Kitchen'
    (too many people: 'Meerkat: Too many people', '4 children in Slide (limit 3)')."""
    if a["kind"] == "crowd":
        return ("Meerkat: Too many people", f"{who(a)} in {a['zone']} (limit {a['limit']})",
                f"crowd|{a['zone']}|{a['start']}")
    if a["kind"] in ACTION_LABEL:
        return (f"Meerkat: {ACTION_LABEL[a['kind']]}", f"{who(a)}, {a['zone']}",
                f"{a['kind']}|{a['id']}|{a['start']}")
    if a["kind"] == "climb":
        return f"Meerkat: {CLIMB_LABEL}", f"{who(a)} on {a['zone']}", f"climb|{a['id']}|{a['zone']}|{a['start']}"
    return f"Meerkat: {ZONE_KINDS[a['kind']]}", f"{who(a)} in {a['zone']}", f"{a['id']}|{a['zone']}|{a['start']}"


def notify_html(new_alerts, sound=True, notify=True):
    """Script for alerts that just started: one beep, one notification each. '' when there is nothing to do.
    Written only when alerts start, and each one's tag differs, so the same script is never rewritten."""
    if not new_alerts or not (sound or notify):
        return ""
    msgs = [notify_message(a) for a in new_alerts] if notify else []
    return (f"<script>(function () {{ var sc = window.__safecradle; if (!sc) return;"
            f"{' sc.beep();' if sound else ''}"
            f" {_js(msgs)}.forEach(function (m) {{ sc.notify(m[0], m[1], m[2]); }}); }})();</script>")


def tiles_html(people):
    c = count_roles(people)
    tiles = "".join(f'<div class="sc-tile" style="--c:{ROLE_COLOUR[k]}"><div class="sc-n">{c[k]}</div>'
                    f'<div class="sc-l">{label}</div></div>'
                    for k, label in (("adult", "adults"), ("child", "children"), ("unknown", "unsure"))
                    if k != "unknown" or c[k])   # nobody is unsure when roles are tagged by hand
    ratio = (f'<div class="sc-ratio">{c["child"] / c["adult"]:.1f} children per adult</div>'
             if c["adult"] and c["child"] else "")
    return _ui(f'<div class="sc-tiles">{tiles}</div>{ratio}')


def zone_cards_html(people, room_zones, alerting=()):
    """A card per zone (room order), then 'outside' / 'unclear' cards when anyone is there."""
    kinds = {z["name"]: alert_settings(z)["kind"] for z in room_zones}
    limits = {z["name"]: alert_settings(z)["max_people"] for z in room_zones}
    cards = []
    for zone, ppl in zone_summary(people, room_zones).items():
        if zone in (OUTSIDE, UNCLEAR) and not ppl:
            continue
        kind = kinds.get(zone, "normal")
        cls = "sc-alerting" if zone in alerting else "sc-busy" if ppl else "sc-empty"
        badge = f'<span class="sc-kind">{ZONE_KINDS[kind]}</span>' if kind != "normal" else ""
        pips = "".join(f'<span class="sc-pip" style="--c:{ROLE_COLOUR.get(p["role"], "var(--unsure)")}" '
                       f'title="{escape(who(p))}"></span>' for p in ppl[:12])
        limit = limits.get(zone)
        of = f'<span class="sc-limit"> / {limit}</span>' if limit is not None else ""   # people limit
        cards.append(f'<div class="sc-zone {cls}"><span class="sc-name">{escape(zone)}</span>{badge}'
                     f'<span class="sc-who">{pips}</span><span class="sc-count">{len(ppl)}{of}</span></div>')
    return _ui(f'<div class="sc-zones">{"".join(cards)}</div>')


def alerts_html(log, now_wall=None, limit=50):
    """Alert history, newest first. Ongoing alerts show 'ongoing since', ended ones how long they lasted."""
    if not log:
        return _ui('<div class="sc-none">No alerts yet. Alerts appear here when someone enters an '
                   'Out of bounds or Watch zone, stands on furniture marked No standing, or a zone has more people than its limit (set on Room setup or with Edit zones).</div>')
    now_wall = time.time() if now_wall is None else now_wall
    ongoing = sum(a["end"] is None for a in log)
    summary = f'{len(log)} alert{"s" if len(log) != 1 else ""}' + (f" · <b>{ongoing} ongoing</b>" if ongoing else "")
    rows = []
    for a in reversed(log[-limit:]):
        status = (f'<span class="sc-ongoing"><span class="sc-dot"></span>ongoing</span>' if a["end"] is None
                  else f"{fmt_secs(a['end'] - a['start'])}")
        fresh = " sc-fresh" if now_wall - a["wall"] < 5 else ""
        rows.append(f'<tr class="{fresh.strip()}"><td>{clock(a["wall"])}</td><td>{escape(who(a))}</td>'
                    f'<td>{escape(a["zone"])}</td><td>{escape(kind_note(a).capitalize())}</td><td>{cue_note(a)}</td><td>{status}</td></tr>')
    more = f'<div class="sc-summary">{len(log) - limit} older not shown</div>' if len(log) > limit else ""
    return _ui(f'<div class="sc-summary">{summary}</div><table class="sc-table"><tr><th>Time</th><th>Who</th>'
               f'<th>Zone</th><th>Kind</th><th>Timing</th><th>Status</th></tr>{"".join(rows)}</table>{more}')


def people_html(people, wall0):
    """Everyone in view: role, zone and since when. wall0 turns tracker times into clock times."""
    if not people:
        return _ui('<div class="sc-none">Nobody in view.</div>')
    rows = []
    for p in sorted(people, key=lambda p: p["id"]):
        zone = "zone unclear" if not p.get("known", True) else (p["zone"] or "outside zones")
        est = ' <span class="sc-est">feet hidden, estimated</span>' if not p.get("sure", True) else ""
        rows.append(f'<tr><td>{p["id"]}</td><td><span class="sc-chip" style="--c:{ROLE_COLOUR.get(p["role"], "var(--unsure)")}">'
                    f'{role_label(p)}</span>{BUSY_BADGE if p.get("busy") else ""}</td><td>{escape(zone)}{est}</td>'
                    f'<td>{clock(wall0 + p["since"])}</td></tr>')
    return _ui('<table class="sc-table"><tr><th>ID</th><th>Role</th><th>Zone</th><th>There since</th></tr>'
               + "".join(rows) + "</table>")


# ---------------------------------------------------------------- main page (clip review)
EVENT_COLOUR = {"strike": "#d32f2f", "push": "#ef6c00", "yank": "#8e24aa", "shake": "#c2185b", "climb": "#00897b"}
EVENT_LABEL = {"strike": "strike", "push": "push", "yank": "yank / drag", "shake": "shake", "climb": "climbing"}


def risk_colour(risk, threshold):
    """Same steps as the risk bar on the annotated video: red at the threshold, amber from 60% of it, else green."""
    return "var(--alert)" if risk >= threshold else "#fab428" if risk >= 0.6 * threshold else "var(--ok)"


def review_status_html(video_name, room, seconds, n_people, n_events):
    parts = ['<span class="sc-badge">REVIEW</span>', f"<b>{escape(video_name)}</b>",
             f'<span class="sc-muted">{escape(room) if room else "no room"}</span>',
             f"{seconds:.0f} s analysed", f"{n_people} people", f"{n_events} flagged"]
    return _ui('<div class="sc-status">' + '<span class="sc-sep">·</span>'.join(parts) + "</div>")


def review_tiles_html(n_events, max_risk, threshold, n_adults, n_children):
    def count(n):   # the number counts up from 0 on load (CSS @property counter); plain text is the fallback
        return f'<span class="sc-v" style="--to:{int(n)}">{int(n)}</span>'
    tiles = [(count(n_events), "flagged for review", "var(--alert)" if n_events else "var(--ok)"),
             (count(round(max_risk)) + '<span class="sc-of">/100</span>', "highest risk", risk_colour(max_risk, threshold)),
             (count(n_adults), "adults", "var(--adult)"), (count(n_children), "children", "var(--child)")]
    return _ui('<div class="sc-tiles sc-4">' + "".join(
        f'<div class="sc-tile" style="--c:{c}"><div class="sc-n">{n}</div><div class="sc-l">{label}</div></div>'
        for n, label, c in tiles) + "</div>")


def event_where(e, has_room):
    """Where a flagged event happened, in words ('' when no room was chosen)."""
    if e.get("zone"):
        return f"in <b>{escape(e['zone'])}</b>" + ("" if e.get("zone_sure", True) else " (estimated)")
    if has_room:
        return "outside named zones" if e.get("zone_sure", True) else "zone unclear: feet hidden"
    return ""


ZONE_EVENT_LABEL = {"out_of_bounds": "Out of bounds", "watch": "Watch: stayed", "left": "Left the area"}


def event_head_html(e, roles, has_room, threshold):
    """Header of one flagged-event card: type chip, time, who, where, and a risk meter."""
    kind = e["type"]
    chips = " → ".join(
        f'<span class="sc-chip" style="--c:{ROLE_COLOUR.get(roles.get(str(i), {}).get("role"), "var(--unsure)")}">'
        f'{escape(roles.get(str(i), {}).get("role", "person"))} {i}</span>'
        for i in (e["actor"], e["target"]) if i is not None)
    where = event_where(e, has_room)
    risk = float(e["risk"])
    if kind in ZONE_EVENT_LABEL:                       # zone alert: no risk score, say how it was timed
        note = cue_note(e)
        return _ui(
            f'<div class="sc-ev"><div class="sc-top"><span class="sc-id">#{e["id"]}</span>'
            f'<span class="sc-type" style="--c:#0277bd">{ZONE_EVENT_LABEL[kind]}</span>'
            f'<span class="sc-when">{e["start"]:.1f} s – {e["end"]:.1f} s</span></div>'
            f'<div>{chips}{" · " + where if where else ""}</div>'
            f'<div class="sc-risk">zone alert{" · " + escape(note) if note else ""} · for review, not a verdict</div></div>')
    return _ui(
        f'<div class="sc-ev"><div class="sc-top"><span class="sc-id">#{e["id"]}</span>'
        f'<span class="sc-type" style="--c:{EVENT_COLOUR.get(kind, "#607d8b")}">possible {EVENT_LABEL.get(kind, escape(kind))}</span>'
        f'<span class="sc-when">{e["start"]:.1f} s – {e["end"]:.1f} s</span></div>'
        f'<div>{chips}{" · " + where if where else ""}</div>'
        f'<div class="sc-meter" style="--c:{risk_colour(risk, threshold)}"><div style="--w:{min(max(risk, 0), 100):.0f}%"></div></div>'
        f'<div class="sc-risk">risk {risk:.0f} / 100 · for review, not a verdict</div></div>')


def all_removed_html():
    return _ui('<div class="sc-card"><b>Every flagged moment was removed from the list.</b><br>'
               '<span class="sc-muted">Use Restore above to bring them back.</span></div>')


def nothing_flagged_html():
    return _ui('<div class="sc-card sc-good"><b>Nothing above the alert threshold.</b><br>'
               '<span class="sc-muted">Lower the alert threshold or the speed settings in the sidebar to see weaker moments.</span></div>')


def empty_review_html():
    return _ui('<div class="sc-card"><span class="sc-badge">READY</span>'
               '<ol><li>Upload a video, or pick one from the <code>videos/</code> folder.</li>'
               '<li>Optionally pick the <b>room</b> it was filmed in, so events say which zone they happened in.</li>'
               '<li>Press <b>Analyse video</b>.</li></ol>'
               '<div class="sc-muted" style="margin-top:8px">Staged clips only: a teammate kneeling or sitting plays '
               'the child, and no real contact.</div></div>')


def safeguards_html():
    return _ui('<div class="sc-foot"><b>Safeguards:</b> flags are for human review only, never a verdict or automatic '
               'report. Video is processed on this computer and faces are blurred. Cameras only in areas the school has disclosed; never '
               'toilets or changing areas. Test only with staged clips.</div>')


def role_row_html(tid, r):
    """One row of the main page's 'People and roles' tab: the current role as a chip, then the details."""
    role = r["role"]
    colour = ROLE_COLOUR.get(role, "var(--unsure)")
    how = {"size": "seen whole", "body": "body size", "colour": "shirt colour"}.get(r.get("basis"), "height only")
    manual = " · <b>changed by hand</b>" if r.get("overridden") else ""
    return _ui(f'<div class="sc-top" style="display:flex;gap:8px;align-items:center;padding-top:6px">'
               f'<span class="sc-id">ID {escape(str(tid))}</span><span class="sc-chip" style="--c:{colour}">{escape(role)}</span>'
               f'<span class="sc-muted">size ratio {r["height_ratio"]} ({how}) · on screen {r["seconds"]} s · '
               f'auto: {escape(r["auto"])}{manual}</span></div>')


# ---------------------------------------------------------------- page chrome (brand layout pieces)
BRAND = {"saffron": "#EB9423", "burrow": "#2D1E14", "dune": "#F7EDDF", "dusk": "#89618B"}
_BRAND_DIR = Path(__file__).resolve().parents[1] / "dashboard" / "static" / "brand"
ICON = str(_BRAND_DIR / "favicon-upper.svg")       # upper-half meerkat on a Dune tile, reads on light and dark sidebars
FAVICON = str(_BRAND_DIR / "favicon-upper-180.png")


def page_chrome(st):
    """Logo in the sidebar plus the Meerkat CSS. Call right after st.set_page_config on every page."""
    st.logo(ICON, size="large")
    st.html(CSS + PAGE_CSS)
    st.html(ONCE_JS, unsafe_allow_javascript=True)


# Switching pages keeps the same document, so this flag survives page changes and the wordmark only animates on load.
ONCE_JS = ("<script>setTimeout(function () { document.documentElement.setAttribute('data-sc-loaded', ''); }, 1500);</script>")


def hero_html(title, sub, eyebrow="Meerkat"):
    """Page header: small eyebrow, big heading, one line of explanation."""
    return _ui(f'<div class="sc-hero"><div><p class="sc-eyebrow">{escape(eyebrow)}</p><h1>{escape(title)}</h1>'
               f'<p>{escape(sub)}</p></div></div>')


def step_html(n, title, hint="", done=False):
    """A numbered step heading ('1  Get a picture'), green tick when done."""
    num = "✓" if done else str(n)
    tip = f'<span class="sc-sub">{escape(hint)}</span>' if hint else ""
    return _ui(f'<div class="sc-step{" sc-done" if done else ""}"><span class="sc-num">{num}</span>'
               f'{escape(title)}{tip}</div>')


def section_html(title, hint=""):
    tip = f'<span class="sc-sub">{escape(hint)}</span>' if hint else ""
    return _ui(f'<div class="sc-section">{escape(title)}{tip}</div>')


def legend_html():
    """What the colours on the annotated video mean (same colours as render.py draws)."""
    items = (("var(--adult)", "Adult"), ("var(--child)", "Child"), ("var(--alert)", "Pair being flagged"),
             ("linear-gradient(90deg,var(--ok),#fab428,var(--alert))", "Risk bar on top"))
    return _ui('<div class="sc-legend">' + "".join(
        f'<span><i style="--c:{c}"></i>{label}</span>' for c, label in items) + "</div>")



# ---------------------------------------------------------------- lookout (analysing) and review progress
_IMG_CACHE = {}


def _img_src(name):
    """A brand image as a data URL, so st.html can show it without a static file route."""
    if name not in _IMG_CACHE:
        _IMG_CACHE[name] = "data:image/svg+xml;base64," + base64.b64encode((_BRAND_DIR / name).read_bytes()).decode()
    return _IMG_CACHE[name]


def lookout_html():
    """Shown while a clip is analysed: the meerkat keeps a lookout, turning to scan left and right."""
    return _ui('<div class="sc-lookout"><div class="sc-scope"><div class="sc-turn"><span class="sc-beam"></span>'
               f'<img src="{_img_src("meerkat-icon.svg")}" alt=""></div><span class="sc-ground"></span></div>'
               '<div><p class="sc-eyebrow">On lookout</p><div class="sc-lt">Watching the clip for you'
               '<span class="sc-dots"><i></i><i></i><i></i></span></div>'
               '<div class="sc-muted">Finding each person and their pose, frame by frame. It all runs on this computer; '
               'nothing is uploaded.</div></div></div>')


# What the review choice under each event card shows (the stored values stay the same).
REVIEW_CHOICE = {"Not reviewed": "To review", "Looks fine": ":material/check: Looks fine",
                 "Concerning": ":material/flag: Concerning"}


def review_progress_html(total, fine, concerning):
    """Header of the flagged list: a ring that fills as moments get a human decision, then an all-done note."""
    head = f'Flagged for review<span class="sc-sub">{total} moment{"s" if total != 1 else ""}</span>'
    if not total:
        return _ui(f'<div class="sc-rp"><div class="sc-rp-title">{head}</div></div>')
    done = fine + concerning
    pct = round(100 * done / total)
    complete = done == total
    centre = (f'<img src="{_img_src("meerkat-icon.svg")}" alt="">' if complete else f"<b>{done}</b>")
    note = (f"All {total} reviewed" if complete else f"{done} of {total} reviewed")
    split = " · ".join(x for x in (f"{fine} look fine" if fine else "", f"{concerning} concerning" if concerning else "") if x)
    done_msg = ('<div class="sc-rp-done">Every flagged moment has a human decision. Flags are never verdicts; '
                'you made the call.</div>' if complete else "")
    return _ui(f'<div class="sc-rp{" sc-complete" if complete else ""}">'
               f'<div class="sc-ring" style="--p:{pct}">'   # ring drawn in CSS (st.html strips SVG)
               f'<span class="sc-ring-c">{centre}</span></div>'
               f'<div><div class="sc-rp-title">{head}</div><div class="sc-rp-l"><b>{note}</b>'
               f'{" · " + split if split else ""}</div></div></div>{done_msg}')


def brand_chart(chart, height=None):
    """Altair chart in Meerkat type, with quiet axes. Colours of the marks are set where the chart is built."""
    chart = chart.configure_axis(grid=True, gridOpacity=0.25, domain=False, tickColor="#8886", labelFont="Inter",
                                 titleFont="Inter", titleFontWeight=600, labelFontSize=12, titleFontSize=12) \
                 .configure_view(strokeWidth=0) \
                 .configure_legend(labelFont="Inter", titleFont="Inter", orient="bottom")
    return chart.properties(height=height) if height else chart
