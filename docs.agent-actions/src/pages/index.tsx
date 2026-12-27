/**
 * The home page at "/": what agent-actions is, how to install it, and where to go next.
 * The styles are under "home page" in src/css/custom.css. The docs are under "/docs/".
 */
import React, {useEffect, useState} from 'react';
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
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  next: '<path d="m9 18 6-6-6-6"/>',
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

type Kind = 'model' | 'tool' | 'person';

/** The actions of examples/contract_reviewer, in run order. */
const ACTIONS: {name: string; kind: Kind; text: string; code: string}[] = [
  {
    name: 'find_clauses', kind: 'model',
    text: 'A model reads each part of the contract and quotes the clauses in it.',
    code: '- name: find_clauses\n  prompt: $contract_reviewer.Find_Clauses\n  schema: clause_findings',
  },
  {
    name: 'check_quotes', kind: 'tool',
    text: 'A Python function keeps a clause only if its quote is really in the text.',
    code: '- name: check_quotes\n  dependencies: [find_clauses]\n  kind: tool\n  impl: check_quotes',
  },
  {
    name: 'confirm_clauses', kind: 'model',
    text: 'A model answers if each quote states its clause. With no quotes left, the action is skipped.',
    code: "- name: confirm_clauses\n  dependencies: [check_quotes]\n  guard:\n    condition: 'check_quotes.kept_count > 0'\n    on_false: skip",
  },
  {
    name: 'assemble_contract', kind: 'tool',
    text: 'A Python function joins the parts of a contract and sets the flags from the policy.',
    code: '- name: assemble_contract\n  dependencies: [confirm_clauses]\n  kind: tool\n  impl: assemble_contract\n  granularity: file',
  },
  {
    name: 'write_memo', kind: 'model',
    text: 'A model writes a short memo. A memo of the wrong length goes back for repair.',
    code: '- name: write_memo\n  dependencies: [assemble_contract]\n  expect:\n    repair: auto',
  },
  {
    name: 'golden_check', kind: 'tool',
    text: 'A Python function compares each review with a known correct answer.',
    code: '- name: golden_check\n  dependencies: [assemble_contract]\n  kind: tool\n  impl: golden_check',
  },
  {
    name: 'approve_review', kind: 'person',
    text: 'The run waits here. The legal lead approves or rejects each review.',
    code: '- name: approve_review\n  dependencies: [write_memo, golden_check]\n  kind: hitl',
  },
];

// Degrees. A fallen domino rests on the next one, so these depend on the gap and the
// thickness that `.agac-dominoes` sets in custom.css.
const STANDING = [15, 7, 2, 0, 0, 0, 0];
const FALLEN = [61, 61, 61, 61, 62, 64, 90];

const KINDS: {kind: Kind; label: string; title: string; text: string; link: string; to: string}[] = [
  {kind: 'model', label: 'LLM', title: 'Models', text: 'A hosted or a local model. The schema checks the answer.', link: 'Write a prompt', to: '/docs/reference/prompts/prompt-store'},
  {kind: 'tool', label: 'Tool', title: 'Tools', text: 'Your own Python function, where the work needs no model.', link: 'Add a tool', to: '/docs/guides/custom-tools'},
  {kind: 'person', label: 'Human review', title: 'People', text: 'The run stops until a person approves or rejects the data.', link: 'Add a review', to: '/docs/guides/human-in-the-loop'},
];
const kindOf = (kind: Kind) => KINDS.find((k) => k.kind === kind)!;

const START = [
  {t: 'Installation', d: 'Install agent-actions and set your API key.', to: '/docs/installation'},
  {t: 'Your first workflow', d: 'Build a workflow of two actions, step by step.', to: '/docs/tutorials/'},
  {t: 'Key concepts', d: 'Actions, dependencies, schemas, context scope and the execution graph.', to: '/docs/tutorials/concepts'},
  {t: 'Design patterns', d: 'Pipelines, parallel processing, map-reduce, routing and review loops.', to: '/docs/guides/design-patterns'},
  {t: 'Look up', d: 'One index of the settings, the commands and the common problems.', to: '/lookup'},
];

export default function Home(): React.JSX.Element {
  const [selected, setSelected] = useState(ACTIONS.length - 1);
  const [running, setRunning] = useState(false);
  const [done, setDone] = useState(0);

  // The run plays once on its own, so the page shows its result without a click.
  useEffect(() => {
    const start = setTimeout(() => setRunning(true), 900);
    return () => clearTimeout(start);
  }, []);
  useEffect(() => {
    if (!running || done === ACTIONS.length) return undefined;
    const next = setTimeout(() => setDone(done + 1), 130);
    return () => clearTimeout(next);
  }, [running, done]);

  const finished = done === ACTIONS.length;
  const resultOf = (i: number) => {
    if (i >= done) return undefined;
    return ACTIONS[i].kind === 'person' ? 'review' : 'ok';
  };
  return (
    <Layout title="agent-actions" description="YAML-native multi-agent DAG workflows with schema-first validation">
      <main className="agac-home">
        <section className="agac-hero">
          <h1>One action falls. <br />The rest cascade.</h1>
          <div>
            <p>
              agent-actions is an agentic workflow engine that runs in your terminal.
              Write an LLM pipeline in YAML. Each action waits for the one before it,
              and the engine checks every answer on the way.
            </p>
            <div className="agac-actions">
              <Link className="agac-btn agac-btn-primary" to="/docs/">Get started {I(IC.arrow)}</Link>
              <button type="button" className="agac-btn" onClick={() => { setDone(0); setRunning(!running); }}>
                {running ? 'Stand them up' : 'Push the first one'}
              </button>
            </div>
          </div>
        </section>
        <div className="agac-lane">
          <div className="agac-floor">
            <div className="agac-dominoes" role="group" aria-label="Actions of the contract_reviewer example">
              {ACTIONS.map((a, i) => (
                <button
                  type="button"
                  key={a.name}
                  data-result={resultOf(i)}
                  aria-pressed={i === selected}
                  onClick={() => setSelected(i)}
                  style={{transform: `rotate(${(i < done ? FALLEN : STANDING)[i]}deg)`}}>
                  <span>{a.name}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
        <div className="agac-run">
          <section aria-labelledby="actions">
            <div className="agac-head">
              <h2 id="actions">Actions</h2>
              <p>The contract_reviewer example. Select an action to read it.</p>
            </div>
            <ol className="agac-list">
              {ACTIONS.map((a, i) => (
                <li key={a.name}>
                  <button type="button" className="agac-step" aria-expanded={i === selected} onClick={() => setSelected(i)}>
                    <b>{a.name}</b>
                    <span>{kindOf(a.kind).label}</span>
                    <span className="g-label" data-result={resultOf(i)}>
                      {i < done && I(a.kind === 'person' ? IC.person : IC.check)}
                      {i >= done ? 'Queued' : a.kind === 'person' ? 'Needs review' : 'Passed'}
                    </span>
                  </button>
                  {i === selected && (
                    <div className="agac-open">
                      <p>{a.text}</p>
                      <pre>{a.code}</pre>
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </section>
          <aside className="agac-side" aria-label="Result">
            <div className="agac-outcome" data-result={finished ? 'review' : undefined} role="status">
              <strong>{finished ? '6 of 7 passed' : '7 actions'}</strong>
              <span>{finished ? 'The last one waits for a person' : 'One file of YAML'}</span>
            </div>
            <dl>
              {KINDS.map((k) => (
                <div key={k.kind}>
                  <dt>{k.title}</dt>
                  <dd>{k.text} <Link to={k.to}>{k.link}</Link></dd>
                </div>
              ))}
            </dl>
          </aside>
        </div>
        <section className="agac-next">
          <div className="agac-head">
            <h2>Where to go next</h2>
            <InstallButton />
          </div>
          <ul className="agac-list">
            {START.map((c) => (
              <li key={c.to}><Link to={c.to}><span><b>{c.t}</b>{c.d}</span>{I(IC.next)}</Link></li>
            ))}
          </ul>
        </section>
      </main>
    </Layout>
  );
}
