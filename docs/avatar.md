# Sam's avatar

Sam's presence on Home is a small robot mascot. It is based on the owner's
reference image: a white robot with a black glass visor face, glowing blue eyes,
an antenna ball, headphone ears, a waving arm and a star badge on its chest.

It is drawn as inline vector SVG, in a polished "3D Pixar-style" finish. No
image file ships. It is shown big, with nothing behind it: no bubble, rings or
circle.

## Look

- **Volume:**
  - every shell part (head, body, arms, feet, ears) is a stack of shading
    layers (see below);
  - the surface reads as glossy soft plastic under a soft cinematic key light
    from the upper left.
- **Shell shading stack:**
  1. a radial key-light base (`shell`);
  2. a clipped ambient-occlusion gradient (`ao`) for the shadowed underside;
  3. a soft specular ellipse;
  4. an optional sharp hotspot;
  5. a cyan rim light on the lower right.
- **Visor:**
  - deep glass with a metallic bezel;
  - a top inner shadow and a curved reflection band with a sharp highlight;
  - a cyan refraction line at the bottom.
- **Eyes:**
  - a layered iris: limbal ring, gradient iris, detail rings, gradient pupil and
    a lower crescent;
  - two catchlights plus a sparkle star;
  - a soft bloom.
- **Grounding:** a dark contact shadow plus a faint cyan light spill on the floor.
- **Colour:** white and pearl shell, Sam blue and cyan accents (`--glow`,
  `--glow2`). The antenna, badge and eyes carry the state colour.

## Layers

| Layer | Where | What it does |
|---|---|---|
| Base | `SamAvatar.tsx`, `.avatar-base` | Static body, head, visor and ears. It is never animated, so its drop shadows are painted once |
| Arms | `.avatar-arms` | The left arm rests. The right arm sways, and waves on wake, greeting and happy. Pivots use `transform-box: view-box` |
| Live | `.avatar-live` | Antenna light, ear lights, badge, eyes, lids, mouths, blush and effects (sparkles, thinking dots, "?", z z, sweat, "…") |
| Expression | `data-expression` on `.presence` | CSS shows, hides and moves parts, using opacity and transform only |
| Motion | `.avatar` and `.avatar-lean` | `.avatar` floats (composited). `.avatar-lean` tilts the head and body per state with springy easing. Blinks and glances come from a sparse random timer that writes data attributes, with no React re-render |

SVG ids are unique per instance (`useId`), so several avatars on one page can't
share gradients.

## States

| State | Trigger | Face | Motion |
|---|---|---|---|
| Idle | ready | soft smile | slow float, random blinks and glances, arm sway |
| Listening | mic open (also attending, waking) | "oh" mouth, wide eyes | leans in and scales with the real mic level, sound arcs by the ears |
| Thinking | thinking, verifying | eyes up and aside, flat mouth | tilt, three thinking dots |
| Speaking | speaking, greeting | animated mouth | head bob |
| Happy | a reply just finished (1.8 s) | closed smiling eyes, big grin | hop, wave, sparkles |
| Confused | Sam just asked a short clarifying question (2.6 s) | squiggle mouth | tilt, bobbing "?" |
| Error | error | small frown | sweat drop, rose antenna |
| Permission | confirmation open | attentive | amber antenna, amber "…" badge |
| Sleeping | waiting for the wake word | closed eyes | slow drift, "z z", dimmed |
| Guest | Guest Mode | violet eyes | violet antenna and accents |
| Action required | Home has items for you | alert | amber antenna |
| Offline | backend down | flat mouth | grey, dim, fully still |

- `data-state` keeps Sam's real interaction state.
- Happy and Confused are only `data-expression` reactions. They never change
  `data-state` or what Sam does.

## Accessibility and performance

- **Reduced motion:** `prefers-reduced-motion` or the app's reduced-motion
  setting stops every animation and transition, and the blink timer does not
  start. Expressions still change, without motion.
- **Screen readers:** one `role="img"` with a state label. The drawing is
  `aria-hidden`.
- **Performance:**
  - only transform and opacity animate;
  - drop-shadow filters sit on the static base layer and are never animated;
  - the float runs on an HTML wrapper the GPU composites;
  - blinks run every 2.4–6.2 s, with no per-frame JS.
- **Verification:** `desktop/src/test/avatar.test.tsx` covers the expression
  mapping, reactions, the drawn character and blink timing.
