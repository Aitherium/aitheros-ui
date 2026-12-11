import React, { useEffect, useState } from 'react';
import type { FairyLead } from './types';

interface FairyOrbClusterProps {
  fairies: FairyLead[];
  waitingCount: number;
  clusterLabel?: string;
  thinking?: boolean;
  onCoreClick: () => void;
  onWaitingClick?: () => void;
  onFairyClick?: (fairy: FairyLead) => void;
}

const DEFAULT_FAIRIES: FairyLead[] = [
  { id: 'atlas', label: 'Atlas', color: '#4ade80', role: 'Planner', active: false },
  { id: 'demiurge', label: 'Demiurge', color: '#f87171', role: 'Builder', active: false },
  { id: 'lyra', label: 'Lyra', color: '#60a5fa', role: 'Research', active: false },
  { id: 'iris', label: 'Iris', color: '#c084fc', role: 'Visuals', active: false },
  { id: 'hera', label: 'Hera', color: '#fbbf24', role: 'Watch', active: false },
  { id: 'vera', label: 'Vera', color: '#2dd4bf', role: 'Docs', active: false },
];

/**
 * Unified Aither Orb + Orbiting Sovereign & Live Cluster Fairies.
 * Renders real live fairy-cluster entries (queued decisions, active sessions, working agents)
 * with clickable orbiting fairies while staying pure CSS GPU-composited (0% idle GPU when hidden).
 */
export const FairyOrbCluster: React.FC<FairyOrbClusterProps> = ({
  fairies,
  waitingCount,
  clusterLabel = '',
  thinking = false,
  onCoreClick,
  onWaitingClick,
  onFairyClick,
}) => {
  const [hidden, setHidden] = useState(
    typeof document !== 'undefined' ? document.hidden : false,
  );

  useEffect(() => {
    const onVis = () => setHidden(document.hidden);
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  const list = fairies.length > 0 ? fairies : DEFAULT_FAIRIES;
  const radius = 66;

  return (
    <div
      className={`ab-cluster ${hidden ? 'is-paused' : ''} ${thinking ? 'is-thinking' : ''}`}
      aria-label="Aither fairy orb cluster"
      data-cluster-label={clusterLabel || undefined}
    >
      <div className="ab-cluster__ring">
        {list.map((f, idx) => {
          const angle = (idx / list.length) * Math.PI * 2 - Math.PI / 2;
          const x = Math.round(Math.cos(angle) * radius);
          const y = Math.round(Math.sin(angle) * radius);
          const isDecision = f.kind === 'decision';
          const isMore = f.kind === 'more';
          return (
            <button
              key={f.key || f.id}
              type="button"
              className={`ab-fairy-dot ${f.active ? 'is-active' : ''} ${isDecision ? 'is-decision' : ''}`}
              style={{
                transform: `translate(${x}px, ${y}px)`,
                background: f.color,
                boxShadow: `0 0 ${f.active || isDecision ? 18 : 10}px ${f.glow || f.color}`,
              }}
              onClick={(e) => {
                e.stopPropagation();
                if (onFairyClick) onFairyClick(f);
                else if (isDecision && onWaitingClick) onWaitingClick();
                else onCoreClick();
              }}
              title={
                f.title ||
                `${f.label} (${f.role})${f.active ? ' · active' : ''}`
              }
              aria-label={f.title || `${f.label} fairy`}
            >
              {isMore && f.count ? <span className="ab-fairy-dot__count">+{f.count}</span> : null}
            </button>
          );
        })}
      </div>

      <button
        type="button"
        className={`ab-cluster__core ${waitingCount > 0 ? 'is-waiting' : ''}`}
        onClick={onCoreClick}
        title="Click to expand to AitherBrowser · Drag background to move"
      >
        <span className="ab-cluster__halo" />
        <span className="ab-cluster__sun" />
      </button>

      {waitingCount > 0 && (
        <button
          type="button"
          className="ab-cluster__waiting-pill"
          onClick={onWaitingClick || onCoreClick}
          title={`${waitingCount} decision${waitingCount === 1 ? '' : 's'} waiting`}
        >
          <span className="ab-cluster__waiting-count">{waitingCount} ›</span>
          <span className="ab-cluster__waiting-label">WAITING</span>
        </button>
      )}
    </div>
  );
};
