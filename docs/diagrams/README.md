# Diagram style guide

The diagrams in this project are hand-drawn SVG files. They teach, so they are held to the same standard as the text: every colour means the same thing everywhere, every picture is explained in words, and every file is reviewable as text. The reasons are in [the learning plan](../design/education-plan.md#7-visual-language).

## Reading a diagram

<details>
<summary>How to read the diagrams: colours and lines</summary>

Red is untrusted (the internet, visitors, attackers). Blue is a control that checks or blocks. Green is something protected (a service or data). Violet is detection, something that watches. Orange is the alert path, which tells someone. A solid arrow is traffic or the order of steps; a dashed violet arrow means watches.

</details>

![How to read the diagrams: colours and lines](legend.svg)

Nested grey-blue boxes are layers, the outer one met first.

## Where a diagram lives

- Next to the README that shows it: `roles/<feature>/diagrams/<name>.svg`. Diagrams of the root README live here, in `docs/diagrams/`.
- Shown with Markdown image syntax, the diagram's title as alt text, and **titled by the diagram in words** right above it: a collapsed block whose summary is the title (the alt text) and whose body is the `<desc>`, word for word. Git hosts show only the alt text to a screen reader, never the SVG's own description, so this keeps the page working without the picture. The text after it says only what the picture cannot: why, and what follows from it. It never repeats the picture's labels.

  ```markdown
  <details>
  <summary>An admin login, step by step</summary>

  An admin login passes six controls in order. …

  </details>

  ![An admin login, step by step](diagrams/login.svg)

  Each control stops something the others do not: …
  ```

## Rules

`ci/check-doc-links.py` enforces the first four in CI.

1. **Accessible:** `role="img"`, a `<title>` (what it shows) and a `<desc>` (the whole diagram in words), linked by `aria-labelledby`.
2. **Self-contained:** no `<script>`, and no external fonts, stylesheets or images. Git hosts strip or block them, and loading them would leak the reader's address. Text uses the system font stack from the palette.
3. **One palette:** the `<style>` contains [palette.css](palette.css) unchanged. Use its classes; never write a colour into an element.
4. **Shown somewhere:** a diagram no README shows is deleted.
5. **Readable at page width:** any width (`width` set to the viewBox width; 800 is a good default), text at least 12 units, about 10 boxes at most. Git hosts and browsers scale a wider diagram down to the page, so its text shrinks with it: check it at page width, and split a picture that only reads at full size into two.
6. **Reviewable source:** one element per line, a comment naming each group (`<!-- Layer 2: access -->`), coordinates on a 4-unit grid, and the same words as the README, so a diff shows what changed and `grep` finds a setting's name in the pictures too.
7. **Checked in both themes** before committing (below).

## Palette

| Class | Means | Light | Dark |
|---|---|---|---|
| `untrusted`, `t-untrusted` | the internet, visitors, attackers | `#b42318` on `#fdecea` | `#f47067` on `#3a1f1f` |
| `control`, `t-control` | a firewall, a login check, a WAF rule | `#1f6a86` on `#e6f1f6` | `#62b2cf` on `#12303b` |
| `protected`, `t-protected` | a service, an account's data | `#2c7a4b` on `#e3f1e8` | `#6cc290` on `#173226` |
| `detection`, `t-detection` | auditd, IDS, scanners, monitoring | `#66509c` on `#efeaf8` | `#a893de` on `#2a2340` |
| `alert`, `t-alert` | mail relay, webhooks, a person | `#a8530b` on `#fbefe2` | `#eea34c` on `#3a2a14` |
| `neutral` | anything else | `#d0d7de` on `#ffffff` | `#444c56` on `#1c2128` |
| `layer1`–`layer4` | nested layers, outermost first | grey-blue, darker inwards | the same, lighter inwards |
| `ink`, `muted` | text, secondary text | `#1f2933`, `#52606d` | `#e6edf3`, `#9aa7b4` |
| `line`, `line-watch` with `#arrow`, `#arrow-watch` | traffic or order; "watches" | grey; dashed violet | the same, lighter |
| `title`, `small` | box headings (15, bold); secondary lines (12) | | |

The dark colours apply through `prefers-color-scheme: dark` inside the file. An image cannot see the git host's own theme switch, so it follows the reader's system setting, and every diagram draws its own background panel (`panel`) to stay readable on either page background.

## Template

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 300" width="800" role="img" aria-labelledby="title desc">
  <title id="title">What the diagram shows</title>
  <desc id="desc">The whole diagram in words: every box, and what each arrow means.</desc>
  <style>
    <!-- paste palette.css here, unchanged -->
  </style>
  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path class="head" d="M0 0L10 5L0 10z"/>
    </marker>
    <marker id="arrow-watch" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path class="head-watch" d="M0 0L10 5L0 10z"/>
    </marker>
  </defs>
  <rect class="panel" x="0.5" y="0.5" width="799" height="299" rx="12"/>

  <!-- First group: name it -->
  <rect class="control" x="24" y="24" width="160" height="64" rx="8"/>
  <text class="ink title" x="40" y="50">Firewall</text>
  <text class="muted small" x="40" y="70">default deny</text>
</svg>
```

## Checking a diagram

Open the file in a browser and switch the system between light and dark mode, or render both with headless Chrome or Chromium:

```bash
chrome --headless --screenshot=light.png --window-size=800,300 --blink-settings=preferredColorScheme=1 file:///path/to/diagram.svg
chrome --headless --screenshot=dark.png  --window-size=800,300 --blink-settings=preferredColorScheme=0 file:///path/to/diagram.svg
```

Look for text that runs past its box, labels that touch lines, and colours that fade into the background. Then run `python3 ci/check-doc-links.py`.
