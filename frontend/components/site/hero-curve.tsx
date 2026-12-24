import type { CSSProperties, ReactNode } from "react";

const timed = (values: Record<string, string>) => values as CSSProperties;

/* Real graphs on one 480 × 300 grid, 40 units to a square, axes through (120, 220). */
const curves = {
  parabola: { formula: "y = x²", path: "M40 60Q120 380 200 60", points: [[80, 180], [160, 180]] },
  line: { formula: "y = ½x + 1", path: "M20 230L460 10", points: [[120, 180], [280, 100]] },
  steps: { formula: "y = ⌊½x⌋", path: "M40 260H120V220H200V180H280V140H360V100H440", points: [[200, 180], [360, 100]] },
  sine: { formula: "y = sin x", path: "M0 220C40 160 80 160 120 220S200 280 240 220S320 160 360 220S440 280 480 220", points: [[120, 220], [240, 220], [360, 220]] },
} satisfies Record<string, { formula: string; path: string; points: number[][] }>;

export type CurveName = keyof typeof curves;

function CurvePlot({ curve }: { curve: CurveName }) {
  const { formula, path, points } = curves[curve];
  return (
    <div aria-hidden="true" className="relative">
    <svg viewBox="0 0 480 300" className="pointer-events-none block h-auto w-full text-white">
      <g className="plot-grid">
        {Array.from({ length: 11 }, (_, n) => <path key={`x${n}`} d={`M${40 + n * 40} 0V300`} />)}
        {Array.from({ length: 7 }, (_, n) => <path key={`y${n}`} d={`M0 ${20 + n * 40}H480`} />)}
      </g>
      <path className="plot-axis" d="M0 220H480M120 0V300" />
      <path className="plot-line" pathLength={1} d={path} />
      {points.map(([x, y], index) => <circle key={x} className="plot-point" cx={x} cy={y} r="6" style={timed({ "--at": `${1.6 + index * 0.15}s` })} />)}
    </svg>
    <p className="step-in absolute bottom-[2%] right-[2%] bg-[#07152d] px-2 font-[Cambria_Math,Cambria,Georgia,serif] text-base italic lg:text-lg" style={timed({ "--at": "1.8s" })}>{formula}</p>
    </div>
  );
}

/** The opening band of a page: a clear title beside a graph that draws itself.
    `form` pages leave the graph off phones, so the form starts sooner. */
export function PageHero({ title, curve, form = false, children }: { title: ReactNode; curve: CurveName; form?: boolean; children: ReactNode }) {
  return (
    <section className="overflow-hidden bg-[#07152d] text-white">
      <div className="mx-auto grid max-w-7xl gap-10 px-5 py-14 sm:py-16 lg:grid-cols-[1.35fr_1fr] lg:items-center lg:gap-16 lg:px-8 lg:py-20">
        <div className="hero-rise min-w-0">
          <h1 className="text-[clamp(2.3rem,9.5vw,3rem)] font-extrabold leading-[1.05] tracking-[-.035em] [overflow-wrap:anywhere] lg:text-6xl">{title}</h1>
          <div className="mt-6 max-w-2xl text-lg leading-8 text-white/80">{children}</div>
        </div>
        <div className={`max-w-60 sm:max-w-sm lg:max-w-none ${form ? "hidden sm:block" : ""}`}><CurvePlot curve={curve} /></div>
      </div>
    </section>
  );
}

const backdrops = {
  phone: { width: 390, height: 560, path: "M-10 545C150 540 270 470 320 300S372 60 400 -20", classes: "sm:hidden" },
  wide: { width: 1440, height: 560, path: "M-10 545C500 540 900 500 1120 330S1330 90 1370 -20", classes: "hidden sm:block" },
};

/** A faint curve behind a dark band that has its own content on the right. */
export function CurveBackdrop({ only }: { only?: keyof typeof backdrops }) {
  return (Object.keys(backdrops) as (keyof typeof backdrops)[]).filter((size) => !only || size === only).map((size) => {
    const { width, height, path, classes } = backdrops[size];
    return (
      <svg key={size} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="xMaxYMax slice" aria-hidden="true" className={`pointer-events-none absolute inset-0 h-full w-full text-white ${classes}`} style={timed({ "--plot": size === "phone" ? "rgba(120,168,240,.24)" : "rgba(120,168,240,.32)" })}>
        <g className="plot-grid" style={{ opacity: 0.06 }}>
          {Array.from({ length: Math.ceil(width / 50) }, (_, n) => <path key={`x${n}`} d={`M${22 + n * 50} 0V${height}`} />)}
          {Array.from({ length: Math.ceil(height / 50) }, (_, n) => <path key={`y${n}`} d={`M0 ${30 + n * 50}H${width}`} />)}
        </g>
        <path className="plot-line" pathLength={1} d={path} />
      </svg>
    );
  });
}
