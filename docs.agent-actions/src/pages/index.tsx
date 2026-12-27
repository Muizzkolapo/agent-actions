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

type Kind = 'write' | 'run' | 'person';

/** The actions of examples/contract_reviewer, in run order. You write a prompt for a model; a tool runs your code. */
const ACTIONS: {name: string; kind: Kind; text: string; code: string}[] = [
  {
    name: 'find_clauses', kind: 'write',
    text: 'A model quotes the clauses in the contract.',
    code: '- name: find_clauses\n  prompt: $contract_reviewer.Find_Clauses\n  schema: clause_findings',
  },
  {
    name: 'check_quotes', kind: 'run',
    text: 'Python drops each quote that is not in the text.',
    code: '- name: check_quotes\n  dependencies: [find_clauses]\n  kind: tool\n  impl: check_quotes',
  },
  {
    name: 'confirm_clauses', kind: 'write',
    text: 'A model confirms each quote. No quotes, no call.',
    code: "- name: confirm_clauses\n  dependencies: [check_quotes]\n  guard:\n    condition: 'check_quotes.kept_count > 0'\n    on_false: skip",
  },
  {
    name: 'assemble_contract', kind: 'run',
    text: 'Python joins the parts and sets the flags.',
    code: '- name: assemble_contract\n  dependencies: [confirm_clauses]\n  kind: tool\n  impl: assemble_contract\n  granularity: file',
  },
  {
    name: 'write_memo', kind: 'write',
    text: 'A model writes a memo. A bad one goes back for repair.',
    code: '- name: write_memo\n  dependencies: [assemble_contract]\n  expect:\n    repair: auto',
  },
  {
    name: 'golden_check', kind: 'run',
    text: 'Python compares each review with a known answer.',
    code: '- name: golden_check\n  dependencies: [assemble_contract]\n  kind: tool\n  impl: golden_check',
  },
  {
    name: 'approve_review', kind: 'person',
    text: 'The run waits until a person approves.',
    code: '- name: approve_review\n  dependencies: [write_memo, golden_check]\n  kind: hitl',
  },
];

// Degrees. A fallen domino rests on the next one, so these depend on the gap and the
// thickness that `.agac-dominoes` sets in custom.css.
const STANDING = [15, 7, 2, 0, 0, 0, 0];
const FALLEN = [61, 61, 61, 61, 62, 64, 90];

/** A turned tile stands on its round corner, so it goes down to touch the floor. The corner is 1.1cqw. */
const pose = (degrees: number) => {
  const turn = (degrees * Math.PI) / 180;
  return `translateY(${(1.1 * (Math.cos(turn) + Math.sin(turn) - 1)).toFixed(3)}cqw) rotate(${degrees}deg)`;
};

const START = [
  {t: 'Installation', kind: 'run', to: '/docs/installation'},
  {t: 'Your first workflow', kind: 'write', to: '/docs/tutorials/'},
  {t: 'Design patterns', kind: 'read', to: '/docs/guides/design-patterns'},
  {t: 'Look up a setting', kind: 'read', to: '/lookup'},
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
  const action = ACTIONS[selected];
  const result = resultOf(selected);
  return (
    <Layout title="agent-actions" description="YAML-native multi-agent DAG workflows with schema-first validation">
      <main className="agac-home">
        <section className="agac-hero">
          <h1>One action falls. <br />The rest cascade.</h1>
          <div>
            <p>Write LLM pipelines in YAML. Every answer is checked before the next action runs.</p>
            <div className="agac-actions">
              <Link className="agac-btn agac-btn-primary" to="/docs/">Get started {I(IC.arrow)}</Link>
              <InstallButton />
            </div>
          </div>
        </section>
        <section className="agac-stage" data-finished={finished} aria-label="The contract_reviewer example">
          <div className="agac-stage-head">
            <span role="status">{finished ? '6 of 7 passed. The last one needs you.' : '7 actions'}</span>
            <button type="button" onClick={() => { setDone(0); setRunning(!running); }}>
              {running ? 'Stand them up' : 'Push the first one'}
            </button>
          </div>
          <div className="agac-lane">
            <div className="agac-floor">
              <div className="agac-dominoes" role="group" aria-label="Actions">
                {ACTIONS.map((a, i) => (
                  <button
                    type="button"
                    key={a.name}
                    data-result={resultOf(i)}
                    aria-pressed={i === selected}
                    onClick={() => setSelected(i)}
                    style={{transform: pose((i < done ? FALLEN : STANDING)[i])}}>
                    <span>{a.name}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>
        <section className="agac-action" aria-label="Selected action">
          <div>
            <h2>{action.name}</h2>
            <span className="g-label" data-result={result}>
              {result && I(result === 'review' ? IC.person : IC.check)}
              {!result ? 'Queued' : result === 'review' ? 'Needs review' : 'Passed'}
            </span>
            <p>{action.text}</p>
          </div>
          <pre data-kind={action.kind}>{action.code}</pre>
        </section>
        <nav className="agac-next" aria-label="Where to go next">
          {START.map((c) => (
            <Link key={c.to} to={c.to} data-kind={c.kind}>{c.t} {I(IC.arrow)}</Link>
          ))}
        </nav>
      </main>
    </Layout>
  );
}
