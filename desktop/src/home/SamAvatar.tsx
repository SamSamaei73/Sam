import { memo, useId, type ReactNode } from "react";

/** A 4-point sparkle star centred on (x, y) with radius r. */
function star(x: number, y: number, r: number): string {
  const k = r * 0.28;
  return `M${x} ${y - r} Q${x + k} ${y - k} ${x + r} ${y} Q${x + k} ${y + k} ${x} ${y + r} Q${x - k} ${y + k} ${x - r} ${y} Q${x - k} ${y - k} ${x} ${y - r} Z`;
}
/** Rounded rectangle path. */
function rr(x: number, y: number, w: number, h: number, r: number): string {
  return `M${x + r} ${y} H${x + w - r} A${r} ${r} 0 0 1 ${x + w} ${y + r} V${y + h - r} A${r} ${r} 0 0 1 ${x + w - r} ${y + h} H${x + r} A${r} ${r} 0 0 1 ${x} ${y + h - r} V${y + r} A${r} ${r} 0 0 1 ${x + r} ${y} Z`;
}
/** Ellipse path. */
function ell(cx: number, cy: number, rx: number, ry: number): string {
  return `M${cx - rx} ${cy} A${rx} ${ry} 0 1 0 ${cx + rx} ${cy} A${rx} ${ry} 0 1 0 ${cx - rx} ${cy} Z`;
}

const EYES = [
  ["l", 163],
  ["r", 237],
] as const;

const HEAD = "M200 62 C268 62 316 100 318 158 C320 212 282 248 200 248 C118 248 80 212 82 158 C84 100 132 62 200 62 Z";
const BODY = "M138 262 C138 248 160 241 200 241 C240 241 262 248 262 262 L266 318 C266 349 238 364 200 364 C162 364 134 349 134 318 Z";
const VISOR = "M200 96 C258 96 288 104 290 160 C292 210 262 226 200 226 C138 226 108 210 110 160 C112 104 142 96 200 96 Z";

type Spec = readonly [cx: number, cy: number, rx: number, ry: number, rotate?: number];

/** Shared lighting gradients (per layer: ids are unique per instance). */
function ShellDefs({ p }: { p: string }) {
  return (
    <>
      {/* key light from the upper left, a cool lavender core shadow */}
      <radialGradient id={`${p}-shell`} cx="0.34" cy="0.26" r="0.9">
        <stop offset="0" stopColor="#ffffff" />
        <stop offset="0.3" stopColor="#f5f7fe" />
        <stop offset="0.62" stopColor="#e0e4f6" />
        <stop offset="0.9" stopColor="#b6bde1" />
        <stop offset="1" stopColor="#99a2d2" />
      </radialGradient>
      {/* ambient occlusion toward the edges */}
      <radialGradient id={`${p}-ao`} cx="0.45" cy="0.38" r="0.72">
        <stop offset="0.7" stopColor="#1c2266" stopOpacity="0" />
        <stop offset="1" stopColor="#1c2266" stopOpacity="0.3" />
      </radialGradient>
      {/* cyan environment rim light from the lower right */}
      <linearGradient id={`${p}-rim`} x1="0.1" y1="0.05" x2="0.9" y2="0.95">
        <stop offset="0.5" stopColor="#9fe3ff" stopOpacity="0" />
        <stop offset="1" stopColor="#7fdcff" stopOpacity="0.9" />
      </linearGradient>
      <radialGradient id={`${p}-spec`}>
        <stop offset="0" stopColor="#ffffff" stopOpacity="0.95" />
        <stop offset="0.45" stopColor="#ffffff" stopOpacity="0.45" />
        <stop offset="1" stopColor="#ffffff" stopOpacity="0" />
      </radialGradient>
    </>
  );
}

/** One glossy soft-plastic shell part: diffuse, occlusion, gloss, hotspot, rim. */
function Shell({ p, id, d, soft, hot }: { p: string; id: string; d: string; soft: Spec; hot?: Spec }) {
  const clip = `${p}-clip-${id}`;
  const [sx, sy, srx, sry, sr = 0] = soft;
  return (
    <g>
      <clipPath id={clip}>
        <path d={d} />
      </clipPath>
      <path d={d} fill={`url(#${p}-shell)`} />
      <g clipPath={`url(#${clip})`}>
        <path d={d} fill={`url(#${p}-ao)`} />
        <ellipse cx={sx} cy={sy} rx={srx} ry={sry} transform={`rotate(${sr} ${sx} ${sy})`} fill={`url(#${p}-spec)`} />
        {hot ? (
          <ellipse cx={hot[0]} cy={hot[1]} rx={hot[2]} ry={hot[3]} transform={`rotate(${hot[4] ?? 0} ${hot[0]} ${hot[1]})`} fill="#fff" opacity="0.92" />
        ) : null}
        <path d={d} fill="none" stroke={`url(#${p}-rim)`} strokeWidth="7" />
      </g>
    </g>
  );
}

/**
 * Sam: a glossy soft-plastic robot with a deep glass visor whose screen face
 * shows Sam's expressions. A Pixar-style 3D look made of inline SVG
 * lighting (key light, occlusion, gloss, hotspot, cyan rim light), with no
 * raster and no backdrop.
 *
 * Three stacked layers keep it smooth:
 *   .avatar-base   all static shading; never animates
 *   .avatar-arms   the arms (wave, sway)
 *   .avatar-live   the screen face, lights and effects; the only part that
 *                  changes per state
 * The lean/tilt is a composited transform on .avatar-lean (see home.css,
 * "Sam the robot").
 */
export const SamAvatar = memo(function SamAvatar() {
  const p = `sa${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  return (
    <div className="avatar-lean">
      <Layer className="avatar-layer avatar-base">
        <defs>
          <ShellDefs p={p} />
          <linearGradient id={`${p}-bezel`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#ffffff" />
            <stop offset="0.55" stopColor="#dde1f5" />
            <stop offset="1" stopColor="#98a1d3" />
          </linearGradient>
          <radialGradient id={`${p}-visor`} cx="0.42" cy="0.32" r="0.82">
            <stop offset="0" stopColor="#2f3668" />
            <stop offset="0.45" stopColor="#151a3d" />
            <stop offset="1" stopColor="#04050e" />
          </radialGradient>
          <linearGradient id={`${p}-vtop`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#000" stopOpacity="0.6" />
            <stop offset="1" stopColor="#000" stopOpacity="0" />
          </linearGradient>
          <linearGradient id={`${p}-reflect`} x1="0" y1="0" x2="0.7" y2="1">
            <stop offset="0" stopColor="#fff" stopOpacity="0.4" />
            <stop offset="1" stopColor="#fff" stopOpacity="0" />
          </linearGradient>
          <linearGradient id={`${p}-stem`} x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#97aae8" />
            <stop offset="0.45" stopColor="#ffffff" />
            <stop offset="1" stopColor="#7586cf" />
          </linearGradient>
          <radialGradient id={`${p}-recess`} cx="0.62" cy="0.7" r="0.9">
            <stop offset="0" stopColor="#24378a" />
            <stop offset="1" stopColor="#070e33" />
          </radialGradient>
          <clipPath id={`${p}-visor-clip`}>
            <path d={VISOR} />
          </clipPath>
        </defs>

        {/* feet with glowing soles */}
        <Shell p={p} id="fl" d={rr(150, 350, 42, 38, 17)} soft={[164, 360, 12, 7]} />
        <Shell p={p} id="fr" d={rr(208, 350, 42, 38, 17)} soft={[222, 360, 12, 7]} />
        <rect className="glow-bloom" x="152" y="380" width="38" height="11" rx="5.5" />
        <rect className="glow-bloom" x="210" y="380" width="38" height="11" rx="5.5" />
        <rect className="glow-line" x="156" y="383" width="30" height="5" rx="2.5" />
        <rect className="glow-line" x="214" y="383" width="30" height="5" rx="2.5" />

        {/* neck shadow, body */}
        <ellipse cx="200" cy="245" rx="47" ry="10" fill="#5f68a8" />
        <ellipse cx="200" cy="243" rx="40" ry="6" fill="#3d4588" opacity="0.6" />
        <Shell p={p} id="body" d={BODY} soft={[168, 266, 30, 16, -12]} hot={[158, 268, 8, 4, -25]} />
        <path className="seam-dark" d="M150 300 C152 330 164 348 176 356 M250 300 C248 330 236 348 224 356" />
        <path className="seam-light" d="M151.5 301 C153.5 331 165.5 349 177.5 357 M251.5 301 C249.5 331 237.5 349 225.5 357" />
        <path className="glow-bloom-stroke" d="M172 347 Q200 354 228 347" />
        <path className="glow-stroke" d="M172 347 Q200 354 228 347" />
        {/* recessed well for the chest badge */}
        <path d={rr(175, 268, 50, 42, 14)} fill="#a9b0dc" />
        <path d={rr(175, 268, 50, 42, 14)} fill="none" stroke="#7c86c4" strokeWidth="1.5" />
        <path d="M177 306 Q200 312 223 306" fill="none" stroke="#fff" strokeWidth="1.5" opacity="0.8" />

        {/* antenna stem and cap (the glass light is in the live layer) */}
        <rect x="196" y="40" width="8" height="26" rx="4" fill={`url(#${p}-stem)`} />
        <Shell p={p} id="cap" d={ell(200, 68, 32, 10)} soft={[188, 64, 14, 4]} />

        {/* head */}
        <Shell p={p} id="head" d={HEAD} soft={[150, 92, 52, 24, -22]} hot={[132, 104, 13, 6, -38]} />

        {/* visor: deep glass in a bevelled bezel */}
        <path d={VISOR} fill="none" stroke={`url(#${p}-bezel)`} strokeWidth="9" />
        <path d={VISOR} fill={`url(#${p}-visor)`} />
        <g clipPath={`url(#${p}-visor-clip)`}>
          <rect x="100" y="94" width="200" height="40" fill={`url(#${p}-vtop)`} />
          <path d="M120 152 C122 116 150 102 200 101 C236 101 262 106 278 120 C248 111 214 110 186 113 C150 117 130 129 120 152 Z" fill={`url(#${p}-reflect)`} />
          <path d="M131 134 C133 123 142 115 153 112 L157 117 C147 121 140 128 137 137 Z" fill="#fff" opacity="0.55" />
          <path d="M136 214 C170 225 230 225 264 214" fill="none" stroke="#7fdcff" strokeWidth="3" strokeLinecap="round" opacity="0.38" />
        </g>
        <path d={VISOR} fill="none" stroke="#070a1e" strokeWidth="1.6" />

        {/* headphone ears: glossy discs with a recessed core */}
        {[84, 316].map((x) => (
          <g key={x}>
            <Shell p={p} id={`ear${x}`} d={ell(x, 162, 22, 40)} soft={[x - 7, 140, 8, 15]} hot={[x - 9, 134, 3, 6]} />
            <path d={ell(x, 162, 15, 31)} fill="none" stroke="#fff" strokeWidth="2" opacity="0.7" />
            <path d={ell(x, 162, 14, 30)} fill={`url(#${p}-recess)`} />
            <path d={ell(x, 162, 14, 30)} fill="none" stroke="#000" strokeWidth="2" opacity="0.25" />
          </g>
        ))}
      </Layer>

      <Layer className="avatar-layer avatar-arms">
        <defs>
          <ShellDefs p={`${p}a`} />
        </defs>
        <g className="arm arm-l">
          <Shell p={`${p}a`} id="al" d={rr(116, 262, 38, 56, 19)} soft={[128, 276, 10, 14]} hot={[126, 272, 3, 6]} />
          <rect className="cuff" x="116" y="284" width="38" height="5" />
        </g>
        <g className="arm arm-r">
          <Shell p={`${p}a`} id="ar" d={rr(246, 212, 38, 56, 19)} soft={[258, 226, 10, 14]} hot={[256, 222, 3, 6]} />
          <rect className="cuff" x="246" y="240" width="38" height="5" />
        </g>
      </Layer>

      <Layer className="avatar-layer avatar-live">
        <defs>
          <radialGradient id={`${p}-iris`} cx="0.5" cy="0.62" r="0.62">
            <stop offset="0" stopColor="#e3fdff" />
            <stop offset="0.18" stopColor="#8cefff" />
            <stop offset="0.42" stopColor="#3a97ff" />
            <stop offset="0.78" stopColor="#1546c4" />
            <stop offset="1" stopColor="#0b1f63" />
          </radialGradient>
          <radialGradient id={`${p}-pupil`}>
            <stop offset="0" stopColor="#01040f" />
            <stop offset="1" stopColor="#0c2770" />
          </radialGradient>
          <radialGradient id={`${p}-eyebloom`}>
            <stop offset="0" stopColor="#5fb8ff" stopOpacity="0.6" />
            <stop offset="1" stopColor="#5fb8ff" stopOpacity="0" />
          </radialGradient>
          <linearGradient id={`${p}-mouth`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#b8335f" />
            <stop offset="0.35" stopColor="#ff7aa3" />
            <stop offset="1" stopColor="#ffb6cb" />
          </linearGradient>
          <radialGradient id={`${p}-mouthbloom`}>
            <stop offset="0" stopColor="#ff6f9a" stopOpacity="0.42" />
            <stop offset="1" stopColor="#ff6f9a" stopOpacity="0" />
          </radialGradient>
          <radialGradient id={`${p}-blush`}>
            <stop offset="0" stopColor="#ff7c9e" stopOpacity="0.7" />
            <stop offset="1" stopColor="#ff7c9e" stopOpacity="0" />
          </radialGradient>
          <radialGradient id={`${p}-gloss`} cx="0.35" cy="0.3" r="0.75">
            <stop offset="0" stopColor="#fff" stopOpacity="0.95" />
            <stop offset="0.38" stopColor="#fff" stopOpacity="0.22" />
            <stop offset="0.8" stopColor="#000" stopOpacity="0" />
            <stop offset="1" stopColor="#001040" stopOpacity="0.38" />
          </radialGradient>
          <linearGradient id={`${p}-badge`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#7fd6ff" />
            <stop offset="1" stopColor="#2a56dc" />
          </linearGradient>
          {EYES.map(([side, cx]) => (
            <clipPath key={side} id={`${p}-eye-${side}`}>
              <circle cx={cx} cy="158" r="27" />
            </clipPath>
          ))}
        </defs>

        {/* antenna: a glass state light with a soft halo */}
        <g className="antenna-glow">
          <circle cx="200" cy="30" r="36" opacity="0.06" />
          <circle cx="200" cy="30" r="29" opacity="0.13" />
          <circle cx="200" cy="30" r="23" opacity="0.24" />
        </g>
        <circle className="antenna-ball" cx="200" cy="30" r="18" />
        <circle cx="200" cy="30" r="18" fill={`url(#${p}-gloss)`} />
        <circle cx="201" cy="34" r="8" fill="#fff" opacity="0.28" />
        <ellipse cx="193" cy="22" rx="6.5" ry="4" transform="rotate(-25 193 22)" fill="#fff" opacity="0.92" />
        <circle cx="209" cy="40" r="1.8" fill="#fff" opacity="0.6" />

        {/* ear lights */}
        {[84, 316].map((x) => (
          <g key={x} className="ear">
            <ellipse className="ear-bloom" cx={x} cy="162" rx="14" ry="30" />
            <ellipse className="ear-rim" cx={x} cy="162" rx="14" ry="30" />
            <path d={star(x, 162, 11)} className="ear-star-glow" />
            <path d={star(x, 162, 8)} className="ear-star" />
          </g>
        ))}

        {/* listening: sound arcs that follow the mic level */}
        <g className="sound">
          <path d="M50 146 Q42 164 50 182" />
          <path d="M38 136 Q26 164 38 192" />
          <path d="M350 146 Q358 164 350 182" />
          <path d="M362 136 Q374 164 362 192" />
        </g>

        {/* chest badge: an emissive panel */}
        <g className="badge-glow">
          <path d={rr(168, 262, 64, 54, 18)} opacity="0.12" />
          <path d={rr(173, 267, 54, 44, 15)} opacity="0.2" />
        </g>
        <path d={rr(179, 272, 42, 34, 11)} fill={`url(#${p}-badge)`} />
        <path d={rr(181, 273, 38, 14, 8)} fill="#fff" opacity="0.24" />
        <path d={rr(179, 272, 42, 34, 11)} fill="none" stroke="#bfeaff" strokeWidth="1.2" opacity="0.8" />
        <path d={star(200, 289, 13)} fill="#bfeaff" opacity="0.35" />
        <path d={star(200, 289, 10)} fill="#f6fcff" />

        {/* eyes */}
        {EYES.map(([side, cx]) => (
          <g key={side} className={`eye eye-${side}`}>
            <circle className="eye-bloom" cx={cx} cy="160" r="36" fill={`url(#${p}-eyebloom)`} />
            <g clipPath={`url(#${p}-eye-${side})`}>
              <g className="eye-open">
                <circle cx={cx} cy="158" r="22.5" fill="#071238" />
                <circle cx={cx} cy="158" r="20.5" fill={`url(#${p}-iris)`} />
                <circle cx={cx} cy="159" r="14" fill="none" stroke="#c8f6ff" strokeWidth="1.2" opacity="0.35" />
                <circle cx={cx} cy="158" r="18" fill="none" stroke="#0b2a7a" strokeWidth="1" opacity="0.55" />
                <circle cx={cx} cy="159" r="9" fill={`url(#${p}-pupil)`} />
                <path d={`M${cx - 13} 166 Q${cx} 177 ${cx + 13} 166`} fill="none" stroke="#a6f3ff" strokeWidth="2" strokeLinecap="round" opacity="0.55" />
                <ellipse cx={cx + 6} cy="150.5" rx="8.2" ry="6.6" transform={`rotate(-22 ${cx + 6} 150.5)`} fill="#fff" />
                <circle cx={cx + 11} cy="157" r="1.8" fill="#fff" opacity="0.85" />
                <path d={star(cx - 7, 166, 4.6)} fill="#fff" />
                <circle className="eye-ring" cx={cx} cy="158" r="23" />
              </g>
              <rect className="lid" x={cx - 30} y="128" width="60" height="30" fill="#12162f" />
            </g>
            <path className="eye-happy eye-closed-glow" d={`M${cx - 16} 164 Q${cx} 146 ${cx + 16} 164`} />
            <path className="eye-happy" d={`M${cx - 16} 164 Q${cx} 146 ${cx + 16} 164`} />
            <path className="eye-sleep eye-closed-glow" d={`M${cx - 14} 158 Q${cx} 168 ${cx + 14} 158`} />
            <path className="eye-sleep" d={`M${cx - 14} 158 Q${cx} 168 ${cx + 14} 158`} />
          </g>
        ))}

        {/* blush: soft glow on the screen */}
        <g className="blush">
          <ellipse cx="141" cy="194" rx="16" ry="8" fill={`url(#${p}-blush)`} />
          <ellipse cx="259" cy="194" rx="16" ry="8" fill={`url(#${p}-blush)`} />
          <path className="blush-lines" d="M132 197 l4 -7 M139 197 l4 -7 M146 197 l4 -7 M252 197 l4 -7 M259 197 l4 -7 M266 197 l4 -7" />
        </g>

        {/* mouths (one at a time) */}
        <g className="mouth">
          <ellipse className="mouth-bloom" cx="200" cy="193" rx="24" ry="15" fill={`url(#${p}-mouthbloom)`} />
          <g className="m m-smile">
            <path d="M190 184 L210 184 Q209 200 200 200 Q191 200 190 184 Z" fill={`url(#${p}-mouth)`} />
            <path d="M193 195 Q200 198 207 195 Q205 199.5 200 199.5 Q195 199.5 193 195 Z" fill="#ffc2d4" />
          </g>
          <g className="m m-big">
            <path d="M185 182 L215 182 Q214 207 200 207 Q186 207 185 182 Z" fill={`url(#${p}-mouth)`} />
            <path d="M190 199 Q200 204 210 199 Q207 206 200 206 Q193 206 190 199 Z" fill="#ffc2d4" />
          </g>
          <ellipse className="m m-talk" cx="200" cy="191" rx="9" ry="8" fill={`url(#${p}-mouth)`} />
          <ellipse className="m m-o" cx="200" cy="191" rx="5" ry="5" fill={`url(#${p}-mouth)`} />
          <path className="m m-line m-flat" d="M191 191 L209 191" />
          <path className="m m-line m-frown" d="M189 196 Q200 186 211 196" />
          <path className="m m-line m-squiggle" d="M188 193 Q194 187 200 193 T212 191" />
        </g>

        {/* state effects */}
        <g className="fx fx-sparkles">
          <path d={star(70, 88, 11)} />
          <path d={star(334, 76, 8)} />
          <path d={star(342, 262, 9)} />
        </g>
        <g className="fx fx-thinking">
          <circle cx="262" cy="52" r="4" />
          <circle cx="278" cy="38" r="5.5" />
          <circle cx="298" cy="24" r="7" />
        </g>
        <text className="fx fx-question" x="262" y="56">?</text>
        <g className="fx fx-zzz">
          <text x="250" y="54">z</text>
          <text x="270" y="32">z</text>
        </g>
        <path className="fx fx-sweat" d="M292 92 C287 104 285 110 292 114 C299 110 297 104 292 92 Z" />
        <g className="fx fx-wait">
          <rect x="254" y="22" width="50" height="26" rx="13" />
          <circle className="dot" cx="268" cy="35" r="3" />
          <circle className="dot" cx="279" cy="35" r="3" />
          <circle className="dot" cx="290" cy="35" r="3" />
        </g>
      </Layer>
    </div>
  );
});

function Layer({ className, children }: { className: string; children: ReactNode }) {
  return (
    <svg viewBox="0 0 400 420" className={className} aria-hidden="true" focusable="false">
      {children}
    </svg>
  );
}
