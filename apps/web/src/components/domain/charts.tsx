"use client";

/**
 * Dashboard charts (Recharts 3). Mark specs follow the dataviz method: single-series ember marks,
 * 2px lines, bars <= 24px with 4px rounded data-ends on the baseline, hairline grid, recessive axes,
 * hover tooltips, no legend for one series, and a screen-reader table for every chart.
 */
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  Line,
  LineChart,
  Tooltip,
  type TooltipContentProps,
  XAxis,
  YAxis,
} from "recharts";
import { formatPercent } from "@/lib/utils";

const C = {
  mark: "var(--color-ember-600)",
  grid: "var(--color-grid)",
  axis: "var(--color-axis)",
  tick: "var(--color-ink-500)",
  surface: "var(--color-canvas)",
  hover: "var(--color-surface)",
  crosshair: "var(--color-ink-300)",
};

const tickStyle = { fill: C.tick, fontSize: 12, fontFamily: "var(--font-sans)" };

function tooltipRenderer(format: (value: number) => string, measure: string) {
  return function ChartTooltip({ active, payload, label }: TooltipContentProps) {
    const first = payload?.[0];
    if (!active || !first) return null;
    return (
      <div className="border border-line bg-canvas px-3 py-2 shadow-[0_4px_16px_rgba(20,20,20,0.08)]">
        <p className="text-xs text-ink-500">{String(label ?? first.payload?.topic ?? "")}</p>
        <p className="tabular text-sm font-semibold text-ink-950">
          {format(Number(first.value))} <span className="font-normal text-ink-500">{measure}</span>
        </p>
      </div>
    );
  };
}

function SrTable({ caption, headers, rows }: { caption: string; headers: [string, string]; rows: [string, string][] }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">{headers[0]}</th>
          <th scope="col">{headers[1]}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([a, b]) => (
          <tr key={a}>
            <th scope="row">{a}</th>
            <td>{b}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function AutoFillTrendChart({ data }: { data: { week: string; rate: number }[] }) {
  const last = data[data.length - 1];
  return (
    <figure className="m-0">
      <div aria-hidden="true">
        <LineChart responsive accessibilityLayer={false} data={data} margin={{ top: 12, right: 40, bottom: 0, left: 0 }} style={{ width: "100%", height: 240 }}>
          <CartesianGrid vertical={false} stroke={C.grid} strokeWidth={1} />
          <XAxis
            dataKey="week"
            tick={tickStyle}
            tickLine={false}
            axisLine={{ stroke: C.axis }}
            interval="preserveStartEnd"
            minTickGap={24}
          />
          <YAxis
            domain={[0.4, 0.8]}
            ticks={[0.4, 0.5, 0.6, 0.7, 0.8]}
            tickFormatter={(v: number) => formatPercent(v)}
            tick={tickStyle}
            tickLine={false}
            axisLine={false}
            width={44}
          />
          <Tooltip
            cursor={{ stroke: C.crosshair, strokeWidth: 1 }}
            content={tooltipRenderer((v) => formatPercent(v), "auto-filled")}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="rate"
            stroke={C.mark}
            strokeWidth={2}
            dot={false}
            activeDot={{ r: 5, fill: C.mark, stroke: C.surface, strokeWidth: 2 }}
            isAnimationActive={false}
          >
            <LabelList
              dataKey="rate"
              content={({ x, y, index, value }) =>
                index === data.length - 1 ? (
                  <text x={Number(x) + 8} y={Number(y) + 4} fill="var(--color-ink-900)" fontSize={12} fontWeight={600}>
                    {formatPercent(Number(value))}
                  </text>
                ) : null
              }
            />
          </Line>
        </LineChart>
      </div>
      <SrTable
        caption={`Weekly auto-fill rate, latest ${last ? formatPercent(last.rate) : "n/a"}`}
        headers={["Week", "Auto-fill rate"]}
        rows={data.map((d) => [d.week, formatPercent(d.rate)])}
      />
    </figure>
  );
}

export function CompletedPerWeekChart({ data }: { data: { week: string; count: number }[] }) {
  return (
    <figure className="m-0">
      <div aria-hidden="true">
        <BarChart responsive accessibilityLayer={false} data={data} margin={{ top: 12, right: 8, bottom: 0, left: 0 }} style={{ width: "100%", height: 240 }}>
          <CartesianGrid vertical={false} stroke={C.grid} strokeWidth={1} />
          <XAxis
            dataKey="week"
            tick={tickStyle}
            tickLine={false}
            axisLine={{ stroke: C.axis }}
            interval="preserveStartEnd"
            minTickGap={24}
          />
          <YAxis allowDecimals={false} tick={tickStyle} tickLine={false} axisLine={false} width={32} />
          <Tooltip
            cursor={{ fill: C.hover }}
            content={tooltipRenderer((v) => String(v), "completed")}
            isAnimationActive={false}
          />
          <Bar dataKey="count" fill={C.mark} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </div>
      <SrTable
        caption="Questionnaires completed per week"
        headers={["Week", "Completed"]}
        rows={data.map((d) => [d.week, String(d.count)])}
      />
    </figure>
  );
}

export function ReviewLoadChart({ data }: { data: { topic: string; open: number }[] }) {
  const sorted = [...data].sort((a, b) => b.open - a.open);
  const height = sorted.length * 34 + 16;
  return (
    <figure className="m-0">
      <div aria-hidden="true">
        <BarChart
          responsive
          accessibilityLayer={false}
          layout="vertical"
          data={sorted}
          margin={{ top: 4, right: 32, bottom: 4, left: 0 }}
          barCategoryGap={10}
          style={{ width: "100%", height }}
        >
          <XAxis type="number" hide domain={[0, "dataMax"]} />
          <YAxis
            type="category"
            dataKey="topic"
            tick={{ ...tickStyle, fill: "var(--color-ink-700)" }}
            tickLine={false}
            axisLine={{ stroke: C.axis }}
            width={150}
          />
          <Tooltip
            cursor={{ fill: C.hover }}
            content={tooltipRenderer((v) => String(v), "open reviews")}
            isAnimationActive={false}
          />
          <Bar dataKey="open" fill={C.mark} maxBarSize={18} radius={[0, 4, 4, 0]} isAnimationActive={false}>
            <LabelList dataKey="open" position="right" offset={8} fill="var(--color-ink-900)" fontSize={12} fontWeight={600} />
          </Bar>
        </BarChart>
      </div>
      <SrTable
        caption="Open review tasks by topic"
        headers={["Topic", "Open reviews"]}
        rows={sorted.map((d) => [d.topic, String(d.open)])}
      />
    </figure>
  );
}
