/**
 * The home page at "/": what agent-actions is, how to install it, and where to go next.
 * The styles are under `.agac-home` in src/css/custom.css. The docs are under "/docs/".
 */
import React, {useState} from 'react';
import Layout from '@theme/Layout';
import Link from '@docusaurus/Link';

const I = (p: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"
    dangerouslySetInnerHTML={{__html: p}} />
);
const IC = {
  arrow: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
};

function InstallButton() {
  const [copied, setCopied] = useState(false);
  const cmd = 'pip install agent-actions';
  return (
    <button
      className="agac-btn agac-btn-install"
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
        <rect className="ink" x="0" y="120" width="190" height="360" rx="12" />
        {bars.map((w, i) => (
          <rect className="on-ink" key={i} x="30" y={168 + i * 48} width={w} height="12" rx="4" />
        ))}
        <rect className="ink" x="212" y="296" width="62" height="8" />
        <path className="ink" d="M270 284 L298 300 L270 316 Z" />
        {tiles.map((w, i) => {
          const y = 12 + i * 84;
          const tool = i === 6;
          return (
            <g key={i}>
              <rect className={tool ? 'tile-tool' : 'tile'} x="322" y={y} width="228" height="64" rx="10"
                strokeWidth="2" strokeDasharray={tool ? '9 7' : undefined} />
              <rect className="bar" x="346" y={y + 26} width={w} height="12" rx="4" />
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const FEATURES = [
  {t: 'Action composition', d: 'Define actions in YAML with explicit dependencies. The engine resolves the execution order.'},
  {t: 'Schema validation', d: 'Every action output is validated against its declared schema before the next action reads it.'},
  {t: 'Built-in repair', d: 'Declare expectations and the framework regenerates failing output, up to a configurable number of iterations.'},
];

const START = [
  {t: 'Installation', d: 'Install agent-actions and set your API key.', to: '/docs/installation'},
  {t: 'Your first workflow', d: 'Build a workflow of two actions, step by step.', to: '/docs/tutorials/'},
  {t: 'Key concepts', d: 'Actions, dependencies, schemas, context scope and the execution graph.', to: '/docs/tutorials/concepts'},
  {t: 'Design patterns', d: 'Pipelines, parallel processing, map-reduce, routing and review loops.', to: '/docs/guides/design-patterns'},
  {t: 'Look up', d: 'One index of the settings, the commands and the common problems.', to: '/lookup'},
];

export default function Home(): React.JSX.Element {
  return (
    <Layout title="agent-actions" description="YAML-native multi-agent DAG workflows with schema-first validation">
      <main className="agac-home">
        <section className="agac-hero">
          <div>
            <h1>One action falls. The rest cascade.</h1>
            <p>
              agent-actions is an agentic workflow engine that runs in your terminal.
              Define an LLM pipeline in YAML. The engine handles orchestration,
              validation and error recovery.
            </p>
            <div className="agac-actions">
              <Link className="agac-btn agac-btn-primary" to="/docs/">Get started {I(IC.arrow)}</Link>
              <InstallButton />
            </div>
          </div>
          <DecomposeArt />
        </section>
        <section className="agac-features">
          {FEATURES.map((f) => (
            <div key={f.t}>
              <h2>{f.t}</h2>
              <p>{f.d}</p>
            </div>
          ))}
        </section>
        <section className="agac-start">
          <h2>Where to go next</h2>
          <ul>
            {START.map((c) => (
              <li key={c.to}><Link to={c.to}><b>{c.t}</b><span>{c.d}</span></Link></li>
            ))}
          </ul>
        </section>
      </main>
    </Layout>
  );
}
