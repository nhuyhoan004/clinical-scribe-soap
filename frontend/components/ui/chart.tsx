/* components/ui/chart.tsx — đồ hoạ số liệu dựng tay bằng SVG.
 * ============================================================================
 *
 * Không dùng thư viện biểu đồ: cả bản tĩnh trước đây và bản Next.js này chỉ cần
 * đúng một dạng cột, mà một thư viện đầy đủ thì nặng hơn cả phần còn lại của
 * trang và lại áp hình thức riêng của nó lên design token trong globals.css.
 */

export type BarPoint = { label: string; value: number; peak?: boolean; ariaLabel?: string };

export type StackedStatusPoint = {
  key: string;
  label: string;
  rangeLabel: string;
  fromAt: string;
  toAt: string;
  open: number;
  closed: number;
  cancelled: number;
  total: number;
  ariaLabel: string;
};

export type ChartEncounterStatus = "open" | "closed" | "cancelled";

/**
 * Biểu đồ cột. Cột được đánh dấu `peak` tô gradient đậm và có chỏm tròn ở đỉnh —
 * chi tiết đặc trưng của biểu đồ trong ảnh tham chiếu.
 */
export function BarChart({
  series,
  label,
  ticks = 5,
  max: maxOverride,
  formatY,
  formatValue,
}: {
  series: BarPoint[];
  label?: string;
  ticks?: number;
  max?: number;
  formatY?: (value: number) => string;
  formatValue?: (value: number) => string;
}) {
  const W = 640;
  const H = 240;
  const padL = 42;
  const padB = 26;
  const padT = 12;
  const max = maxOverride || Math.max(...series.map((point) => point.value), 1);
  const innerW = W - padL - 8;
  const innerH = H - padB - padT;
  const slot = innerW / series.length;
  const barW = Math.min(34, slot * 0.42);

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label || "Biểu đồ cột"}>
        {/* Gradient cho cột nổi bật. */}
        <defs>
          <linearGradient id="barPeak" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#3683F8" />
            <stop offset="100%" stopColor="#BFD9FD" />
          </linearGradient>
        </defs>

        {/* Lưới ngang + nhãn trục tung. */}
        {Array.from({ length: ticks + 1 }, (_, i) => {
          const y = padT + (innerH / ticks) * i;
          const value = Math.round((max / ticks) * (ticks - i));
          return (
            <g key={`tick-${i}`}>
              <line x1={padL} x2={W - 8} y1={y} y2={y} className="chart__grid" />
              <text x={padL - 8} y={y + 3} textAnchor="end" className="chart__axis">
                {formatY ? formatY(value) : String(value)}
              </text>
            </g>
          );
        })}

        {series.map((point, index) => {
          const h = Math.max(2, (point.value / max) * innerH);
          const x = padL + slot * index + (slot - barW) / 2;
          const y = padT + innerH - h;

          return (
            <g key={`bar-${index}`}>
              <title>{point.ariaLabel || `${point.label}: ${point.value}`}</title>
              <rect
                x={x}
                y={y}
                width={barW}
                height={h}
                rx={Math.min(8, barW / 2)}
                className={`chart__bar${point.peak ? " is-peak" : ""}`}
              />
              {point.peak ? <circle cx={x + barW / 2} cy={y} r={5.5} className="chart__cap" /> : null}
              <text x={x + barW / 2} y={H - 7} textAnchor="middle" className="chart__axis">
                {point.label}
              </text>
              {/* Số hiện thẳng trên đầu MỌI cột. Trước đây dùng một hộp chú giải
                  nền đen nổi đè lên vùng vẽ: nó che mất cột bên cạnh và chỉ đọc
                  được đúng một tháng, muốn xem tháng khác thì không có cách nào. */}
              <text
                x={x + barW / 2}
                y={y - (point.peak ? 15 : 8)}
                textAnchor="middle"
                className={`chart__value${point.peak ? " is-peak" : ""}`}
              >
                {formatValue ? formatValue(point.value) : String(point.value)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/**
 * Cột chồng trạng thái ca khám. Mỗi phần màu là một nút drill-down có thể bấm
 * bằng chuột hoặc Enter/Space; SVG vẫn có title để đọc khi rê chuột.
 */
export function StackedStatusChart({
  series,
  label,
  onSelect,
}: {
  series: StackedStatusPoint[];
  label: string;
  onSelect?: (point: StackedStatusPoint, status: ChartEncounterStatus) => void;
}) {
  const W = 760;
  const H = 278;
  const padL = 42;
  const padR = 10;
  const padT = 24;
  const padB = 34;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;
  const max = Math.max(...series.map((point) => point.total), 1);
  const roundedMax = Math.max(4, Math.ceil(max / 4) * 4);
  const slot = innerW / Math.max(series.length, 1);
  const barW = Math.min(34, slot * 0.58);
  const statuses: ChartEncounterStatus[] = ["closed", "open", "cancelled"];
  const names: Record<ChartEncounterStatus, string> = {
    open: "Đang mở",
    closed: "Đã đóng",
    cancelled: "Đã huỷ",
  };

  return (
    <div className="chart chart--stacked">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {Array.from({ length: 5 }, (_, index) => {
          const y = padT + (innerH / 4) * index;
          const value = Math.round((roundedMax / 4) * (4 - index));
          return (
            <g key={`stack-tick-${index}`}>
              <line x1={padL} x2={W - padR} y1={y} y2={y} className="chart__grid" />
              <text x={padL - 8} y={y + 3} textAnchor="end" className="chart__axis">
                {value}
              </text>
            </g>
          );
        })}

        {series.map((point, index) => {
          const x = padL + slot * index + (slot - barW) / 2;
          let accumulated = 0;
          return (
            <g key={point.key}>
              {statuses.map((status) => {
                const value = point[status];
                if (!value) return null;
                const height = (value / roundedMax) * innerH;
                const y = padT + innerH - ((accumulated + value) / roundedMax) * innerH;
                accumulated += value;
                const interactive = Boolean(onSelect);
                const ariaLabel = `${point.rangeLabel}, ${names[status]}: ${value} ca. Mở danh sách đã lọc.`;
                return (
                  <g
                    key={status}
                    className={`chart__segment chart__segment--${status}`}
                    role={interactive ? "button" : undefined}
                    tabIndex={interactive ? 0 : undefined}
                    aria-label={interactive ? ariaLabel : undefined}
                    onClick={() => onSelect?.(point, status)}
                    onKeyDown={(event) => {
                      if (!interactive || (event.key !== "Enter" && event.key !== " ")) return;
                      event.preventDefault();
                      onSelect?.(point, status);
                    }}
                  >
                    <title>{`${point.rangeLabel} · ${names[status]}: ${value}`}</title>
                    <rect x={x} y={y} width={barW} height={Math.max(2, height)} rx={3} />
                  </g>
                );
              })}
              {point.total ? (
                <text
                  x={x + barW / 2}
                  y={padT + innerH - (point.total / roundedMax) * innerH - 7}
                  textAnchor="middle"
                  className="chart__value"
                >
                  {point.total}
                </text>
              ) : null}
              <text x={x + barW / 2} y={H - 9} textAnchor="middle" className="chart__axis">
                {point.label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/** Vòng tròn tiến độ vẽ bằng stroke-dasharray. */
export function Ring({
  percent,
  size = 92,
  caption = "",
  stroke = 9,
}: {
  percent: number;
  size?: number;
  caption?: string;
  stroke?: number;
}) {
  const r = (size - stroke) / 2;
  const circumference = 2 * Math.PI * r;
  const filled = (Math.max(0, Math.min(100, percent)) / 100) * circumference;

  return (
    <div className="ring" style={{ width: `${size}px`, height: `${size}px` }}>
      <div>
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#EEF1F4" strokeWidth={stroke} />
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke="#3683F8"
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={`${filled} ${circumference}`}
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        </svg>
      </div>
      <div className="ring__label">
        <div className="ring__value">{`${Math.round(percent)}%`}</div>
        {caption ? <div className="ring__cap">{caption}</div> : null}
      </div>
    </div>
  );
}

export function Meter({ percent, min = "0", max = "100%" }: { percent: number; min?: string; max?: string }) {
  return (
    <div>
      <div className="meter">
        <div className="meter__fill" style={{ width: `${Math.max(0, Math.min(100, percent))}%` }} />
      </div>
      <div className="meter__scale">
        <span>{min}</span>
        <span>{max}</span>
      </div>
    </div>
  );
}
