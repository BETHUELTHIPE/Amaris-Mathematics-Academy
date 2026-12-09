"use client";

import { Component, Suspense, lazy, useEffect, useRef, useState, type ReactNode } from "react";

const TeachingVisual = lazy(() => import("./chart-visuals").then(module => ({ default: module.TeachingChartVisual })));
const HistoryVisual = lazy(() => import("./chart-visuals").then(module => ({ default: module.HistoryChartVisual })));

class OptionalChartBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <p className="p-4 text-sm text-[#465a77]">Chart unavailable. See the data table below.</p>
      : this.props.children;
  }
}

type Chart =
  | { kind: "teaching"; rows: { label: string; value: number }[]; target?: number }
  | { kind: "history"; monthly: { month: string; earnings: string }[] };

export function ChartOnView(chart: Chart) {
  const host = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const node = host.current;
    if (!node || visible) return;
    if (!("IntersectionObserver" in window)) { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        setVisible(true);
        observer.disconnect();
      }
    }, { rootMargin: "96px" });
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible]);

  const placeholder = <div className="h-full rounded-xl bg-[#f1f5fb]" />;
  return <div ref={host} aria-hidden="true" className={`mt-4 w-full min-w-0 ${chart.kind === "history" ? "h-64" : "h-60"}`}>
    {visible
      ? <OptionalChartBoundary><Suspense fallback={placeholder}>
          {chart.kind === "teaching" ? <TeachingVisual rows={chart.rows} target={chart.target} /> : <HistoryVisual monthly={chart.monthly} />}
        </Suspense></OptionalChartBoundary>
      : placeholder}
  </div>;
}
