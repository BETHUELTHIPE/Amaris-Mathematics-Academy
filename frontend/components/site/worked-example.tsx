import type { CSSProperties } from "react";

const at = (seconds: number) => ({ "--at": `${seconds}s` }) as CSSProperties;

const steps = [
  { label: "Start with the question", working: <>x² − 4x + 3 = 0</> },
  { label: "Factorise", working: <>(x − 1)(x − 3) = 0</> },
  { label: "Read off the answers", working: <>x = 1 <span className="font-sans text-base not-italic text-[#60708a]">or</span> x = 3</> },
];

/** A real solution that writes itself one step at a time, next to its graph. */
export function WorkedExample() {
  return (
    <div data-play className="grid overflow-hidden rounded-3xl bg-white shadow-[0_24px_70px_rgba(7,21,45,.16)] ring-1 ring-[#dce4ef] lg:grid-cols-[1fr_330px]">
      <ol className="grid content-center gap-x-8 gap-y-6 p-6 sm:grid-cols-3 sm:p-9">
        {steps.map(({ label, working }, index) => (
          <li key={label} className="step-in border-l-[3px] border-[#ffcc66] pl-4" style={at(0.35 + index * 0.6)}>
            <p className="text-sm font-semibold text-[#526280]">{label}</p>
            <p className="mt-2 whitespace-nowrap font-[Cambria_Math,Cambria,Georgia,serif] text-[1.6rem] italic leading-tight text-[#0a1b36] sm:text-[1.35rem] xl:text-[1.7rem]">{working}</p>
          </li>
        ))}
      </ol>
      <div className="relative bg-[#0b2a5b] text-white">
        <svg viewBox="0 0 330 176" className="pointer-events-none block h-auto w-full" role="img" aria-label="Graph of y = x² − 4x + 3 crossing the x-axis at 1 and 3">
          <g className="plot-grid">
            {[40, 90, 140, 190, 240, 290].map((x) => <path key={x} d={`M${x} 0V176`} />)}
            {[22, 70, 118, 166].map((y) => <path key={y} d={`M0 ${y}H330`} />)}
          </g>
          <path className="plot-axis" d="M0 118H330M90 0V176" />
          <path className="plot-line" pathLength={1} d="M80 25.8Q190 258.2 300 25.8" style={{ "--at": ".9s", "--draw": "1.3s" } as CSSProperties} />
          <circle className="plot-point" cx="140" cy="118" r="6" style={at(1.95)} />
          <circle className="plot-point" cx="240" cy="118" r="6" style={at(2.1)} />
        </svg>
        {/* HTML labels keep a readable size when the graph scales. */}
        <span aria-hidden="true" className="absolute left-[29%] top-[70%] bg-[#0b2a5b] px-1 text-sm font-semibold">x = 1</span>
        <span aria-hidden="true" className="absolute left-[75.5%] top-[70%] bg-[#0b2a5b] px-1 text-sm font-semibold">x = 3</span>
      </div>
    </div>
  );
}
