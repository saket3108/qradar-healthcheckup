/** Static, decorative data-flow pattern for the sign-in background: faint curves and nodes, no animation, no letters. */
export function NetworkBackdrop() {
  const nodes: [number, number][] = [[120, 140], [330, 260], [560, 120], [820, 300], [1060, 160], [1290, 280], [1500, 120], [240, 620], [520, 740], [780, 640], [1040, 760], [1330, 660], [1520, 780]];
  return (
    <svg data-testid="network-backdrop" aria-hidden="true" className="pointer-events-none absolute inset-0 size-full opacity-[0.35]" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice">
      <g fill="none" stroke="hsl(var(--primary))" strokeOpacity="0.35" strokeWidth="1">
        <path d="M 120 140 C 220 140, 240 260, 330 260 S 480 120, 560 120 S 740 300, 820 300 S 980 160, 1060 160 S 1210 280, 1290 280 S 1430 120, 1500 120" />
        <path d="M 240 620 C 360 620, 400 740, 520 740 S 680 640, 780 640 S 940 760, 1040 760 S 1220 660, 1330 660 S 1450 780, 1520 780" />
        <path d="M 330 260 C 300 400, 260 500, 240 620" strokeDasharray="3 7" />
        <path d="M 820 300 C 800 420, 790 520, 780 640" strokeDasharray="3 7" />
        <path d="M 1290 280 C 1300 420, 1320 540, 1330 660" strokeDasharray="3 7" />
      </g>
      <g fill="hsl(var(--info))" fillOpacity="0.7">
        {nodes.map(([x, y]) => <circle key={`${x}-${y}`} cx={x} cy={y} r="3" />)}
      </g>
    </svg>
  );
}
