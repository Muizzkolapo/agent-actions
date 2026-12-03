/**
 * Homepage — src/pages/index.tsx
 * Landing page: hero with the prompt-to-steps drawing from the slide deck,
 * features and quick links. Wrapped in <Layout> so it gets the themed
 * navbar + footer. Styling lives in src/css/custom.css under `.agac-home`.
 *
 * Lives at the site root "/". Docs remain under "/docs/".
 */
import React, {useState} from 'react';
import Layout from '@theme/Layout';
import Link from '@docusaurus/Link';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';

const I = (p: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"
    dangerouslySetInnerHTML={{__html: p}} />
);
const IC = {
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  arrow: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  layers: '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
  repeat: '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
  branch: '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
};

function InstallButton() {
  const [copied, setCopied] = useState(false);
  const cmd = 'pip install agent-actions';
  return (
    <button
      className={'agac-btn agac-btn-ghost' + (copied ? ' copied' : '')}
      onClick={() => {
        if (navigator.clipboard) navigator.clipboard.writeText(cmd).catch(() => {});
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}>
      {copied ? 'Copied' : cmd}
      {I(copied ? IC.check : IC.copy)}
    </button>
  );
}

/** One big prompt becomes seven narrow steps; the dashed one is plain code. */
function DecomposeArt() {
  const bars = [120, 96, 132, 104, 118, 90];
  const tiles = [118, 96, 130, 108, 84, 140, 104];
  return (
    <div className="agac-art" aria-hidden="true">
      <svg viewBox="0 0 552 600" fill="none">
        <rect className="block" x="0" y="120" width="190" height="360" rx="22" fill="#16171A" />
        {bars.map((w, i) => (
          <rect key={i} x="30" y={168 + i * 48} width={w} height="12" rx="6" fill={i === 0 ? '#E2457F' : '#4A4D57'} />
        ))}
        <rect x="212" y="294" width="62" height="12" rx="6" fill="#C2255C" />
        <path d="M270 282 L298 300 L270 318 Z" fill="#C2255C" />
        {tiles.map((w, i) => {
          const y = 12 + i * 84;
          const tool = i === 6;
          return (
            <g key={i}>
              <rect className={tool ? 'tile-tool' : 'tile'} x="322" y={y} width="228" height="64" rx="16"
                strokeWidth={tool ? 2.5 : 2} strokeDasharray={tool ? '9 7' : undefined} />
              {!tool && <rect x="322" y={y} width="12" height="64" rx="6" fill="#C2255C" />}
              <rect className={tool ? 'bar-tool' : 'bar'} x="356" y={y + 26} width={w} height="12" rx="6" />
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const LOGO = (
  <svg width="22" height="22" viewBox="0 0 100 100" fill="none" aria-hidden="true">
    <rect x="8" y="20" width="13" height="54" rx="4" fill="#64748b" transform="rotate(-30 14 68)" />
    <rect x="28" y="22" width="13" height="56" rx="4" fill="#334155" opacity="0.4" transform="rotate(-15 34 76)" />
    <rect x="50" y="22" width="13" height="60" rx="4" fill="#334155" opacity="0.6" transform="rotate(-5 56 80)" />
    <rect x="72" y="18" width="15" height="68" rx="4" fill="#334155" />
  </svg>
);

const FEATURES = [
  {ic: IC.layers, n: '01', t: 'Action composition', d: 'Define actions in YAML with explicit dependencies. The engine resolves the execution order — each domino knows when to fall.'},
  {ic: IC.check, n: '02', t: 'Schema validation', d: 'Every action output is validated against its declared schema. With an `expect:` block, output that fails validation is regenerated.'},
  {ic: IC.repeat, n: '03', t: 'Built-in repair', d: 'Declare expectations and the framework regenerates failing output, up to a configurable number of iterations. A failed domino doesn’t break the chain — it tries again.'},
];

const QNAV = [
  {path: 'Start here', ic: IC.play, t: 'Get started', d: 'Install agent-actions and run your first workflow.', c: '2 docs', to: '/docs/installation'},
  {path: 'Tutorial', ic: IC.layers, t: 'Key concepts', d: 'Actions, dependencies, schemas, context scoping, and the execution DAG.', c: 'tutorial', to: '/docs/tutorials/concepts'},
  {path: 'Guides', ic: IC.repeat, t: 'Design patterns', d: 'Sequential pipelines, parallel processing, map-reduce, conditional routing, review loops, and iterative refinement.', c: '5 guides', to: '/docs/guides/design-patterns'},
  {path: 'Reference', ic: IC.branch, t: 'CLI reference', d: 'Reference for each agac command.', c: 'reference', to: '/docs/reference/cli'},
];

export default function Home(): JSX.Element {
  const {siteConfig} = useDocusaurusContext();
  const version = (siteConfig.customFields?.agentActionsVersion as string) || '0.0.0';
  return (
    <Layout title="agent-actions" description="YAML-native multi-agent DAG workflows with schema-first validation">
      <div className="agac-home">
        <div className="agac-home-inner">

          <section className="agac-hero">
            <div className="agac-hero-grid">
              <div>
                <div className="agac-eyebrow">{LOGO} agent-actions v{version}</div>
                <h1 className="agac-hero-title">One action falls.<br />The rest <span className="sig">cascade.</span></h1>
                <p className="agac-hero-sub">
                  agent-actions is an agentic workflow engine that runs in your terminal.
                  Define an LLM pipeline in YAML — the engine handles orchestration,
                  validation, and error recovery.
                </p>
                <div className="agac-actions">
                  <Link className="agac-btn agac-btn-primary" to="/docs/">Get started {I(IC.arrow)}</Link>
                  <InstallButton />
                </div>
              </div>

              <DecomposeArt />
            </div>
          </section>

          <section className="agac-features">
            {FEATURES.map((f) => (
              <div className="agac-feature" key={f.n}>
                <span className="agac-feature-idx">{f.n}</span>
                <div className="agac-feature-ic">{I(f.ic)}</div>
                <h3>{f.t}</h3>
                <p>{f.d}</p>
              </div>
            ))}
          </section>

          <section className="agac-qnav">
            <div className="agac-qnav-head">
              <div className="agac-qnav-title">Find your branch</div>
            </div>
            <div className="agac-qnav-grid">
              {QNAV.map((c) => (
                <Link className="agac-qnav-card" to={c.to} key={c.path}>
                  <div className="agac-qnav-card-top">
                    <span className="path">{c.path}</span>
                    {I(c.ic)}
                  </div>
                  <h4>{c.t}</h4>
                  <p>{c.d}</p>
                  <span className="count">{c.c}</span>
                </Link>
              ))}
            </div>
          </section>

        </div>
      </div>
    </Layout>
  );
}
