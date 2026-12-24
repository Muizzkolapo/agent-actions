import React, {useState} from 'react';
import CodeBlock from '@theme/CodeBlock';

const OUTCOMES = {
  skip: ['Does not run', 'Its original content', 'No model call'],
  filter: ['Does not run', 'Nothing', 'No model call'],
  warn: ['Runs', 'New output', 'One model call, and a warning in the log'],
} as const;
type Mode = keyof typeof OUTCOMES;
const LABELS = ['This action', 'The next action receives', 'Cost'];

/** Shows what each `on_false` value does to a record that fails the condition of a guard. */
export default function GuardOutcomes(): React.JSX.Element {
  const [mode, setMode] = useState<Mode>('skip');
  return (
    <div className="g-outcomes">
      <CodeBlock language="yaml">
        {`- name: draft_reply\n  dependencies: [classify_message]\n  guard:\n    condition: 'classify_message.category != "spam"'\n    on_false: ${mode}`}
      </CodeBlock>
      <div className="g-segment" role="group" aria-label="Value of on_false">
        {(Object.keys(OUTCOMES) as Mode[]).map((id) => (
          <button type="button" key={id} aria-pressed={id === mode} onClick={() => setMode(id)}>{id}</button>
        ))}
      </div>
      <dl aria-live="polite">
        {LABELS.map((label, i) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{OUTCOMES[mode][i]}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
