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

const KINDS: {kind: Kind; title: string; text: string; link: string; to: string}[] = [
  {kind: 'model', title: 'Models', text: 'Send a prompt to a hosted or a local model. The schema checks the answer.', link: 'Write a prompt', to: '/docs/reference/prompts/prompt-store'},
  {kind: 'tool', title: 'Tools', text: 'Run your own Python function where the work needs no model.', link: 'Add a tool', to: '/docs/guides/custom-tools'},
  {kind: 'person', title: 'People', text: 'Stop the run until a person approves or rejects the data.', link: 'Add a review', to: '/docs/guides/human-in-the-loop'},
];

const START = [
  {t: 'Installation', d: 'Install agent-actions and set your API key.', to: '/docs/installation'},
  {t: 'Your first workflow', d: 'Build a workflow of two actions, step by step.', to: '/docs/tutorials/'},
  {t: 'Key concepts', d: 'Actions, dependencies, schemas, context scope and the execution graph.', to: '/docs/tutorials/concepts'},
  {t: 'Design patterns', d: 'Pipelines, parallel processing, map-reduce, routing and review loops.', to: '/docs/guides/design-patterns'},
  {t: 'Look up', d: 'One index of the settings, the commands and the common problems.', to: '/lookup'},
];

export default function Home(): React.JSX.Element {
  const [selected, setSelected] = useState(0);
  const [fallen, setFallen] = useState(false);
  const action = ACTIONS[selected];
  return (
    <Layout title="agent-actions" description="YAML-native multi-agent DAG workflows with schema-first validation">
      <main className="agac-home">
        <section className="agac-hero agac-wrap">
          <h1>One action falls. The rest cascade.</h1>
          <div>
            <p>
              agent-actions is an agentic workflow engine that runs in your terminal.
              Write an LLM pipeline in YAML. Each action waits for the one before it,
              and the engine checks every answer on the way.
            </p>
            <div className="agac-actions">
              <Link className="agac-btn agac-btn-primary" to="/docs/">Get started {I(IC.arrow)}</Link>
              <button type="button" className="agac-btn" onClick={() => setFallen(!fallen)}>
                {fallen ? 'Stand them up' : 'Push the first one'}
              </button>
            </div>
          </div>
        </section>
        <div className="agac-wrap">
          <div className="agac-lane">
            <div className="agac-floor">
              <div className="agac-dominoes" role="group" aria-label="Actions of the contract_reviewer example">
                {ACTIONS.map((a, i) => (
                  <button
                    type="button"
                    key={a.name}
                    data-kind={a.kind}
                    aria-pressed={i === selected}
                    onClick={() => setSelected(i)}
                    style={{
                      transform: `rotate(${(fallen ? FALLEN : STANDING)[i]}deg)`,
                      transitionDelay: `${(fallen ? i : ACTIONS.length - 1 - i) * 0.13}s`,
                    }}>
                    <span>{a.name}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
        <section className="agac-action agac-wrap" aria-label="Selected action" aria-live="polite">
          <div>
            <h2>{action.name}</h2>
            <p>{action.text}</p>
            <p className="agac-hint">Select a domino to read its action. This is the contract_reviewer example.</p>
          </div>
          <pre data-kind={action.kind}>{action.code}</pre>
        </section>
        <section className="agac-kinds" aria-label="Kinds of action">
          {KINDS.map((k) => (
            <div key={k.kind} data-kind={k.kind}>
              <h2>{k.title}</h2>
              <p>{k.text}</p>
              <Link to={k.to}>{k.link}</Link>
            </div>
          ))}
        </section>
        <section className="agac-start agac-wrap">
          <div className="agac-start-head">
            <h2>Where to go next</h2>
            <InstallButton />
          </div>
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
