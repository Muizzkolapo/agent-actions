import React, {useEffect, useMemo, useRef, useState} from 'react';
import clsx from 'clsx';
import Layout from '@theme/Layout';
import Link from '@docusaurus/Link';
import CodeBlock from '@theme/CodeBlock';
import useBrokenLinks from '@docusaurus/useBrokenLinks';
import {LOOKUP, type LookupEntry, type LookupKind} from '@site/src/data/lookup';
import styles from './styles.module.css';

const KINDS: {id: LookupKind | 'all'; label: string}[] = [
  {id: 'all', label: 'All'},
  {id: 'setting', label: 'Settings'},
  {id: 'command', label: 'Commands'},
  {id: 'problem', label: 'Problems'},
];

const TINT = {setting: 'write', command: 'run', problem: undefined};

const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9_]+/g, '-');

const haystack = new Map(
  LOOKUP.map((e) => [
    e,
    [e.name, e.summary, e.where, e.text, e.facts.flat().join(' '), e.code, e.keywords ?? ''].join(' ').toLowerCase(),
  ]),
);

/** Entries that hold every word: a match in the name first, then in the summary, then anywhere. */
function search(query: string): LookupEntry[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return LOOKUP;
  const rank = (e: LookupEntry) => {
    const name = e.name.toLowerCase();
    if (name === words.join(' ')) return 0;
    if (words.every((w) => name.includes(w))) return 1;
    return words.every((w) => `${name} ${e.summary.toLowerCase()}`.includes(w)) ? 2 : 3;
  };
  return LOOKUP.filter((e) => words.every((w) => haystack.get(e)!.includes(w))).sort((a, b) => rank(a) - rank(b));
}

function Detail({entry, onPick}: {entry: LookupEntry; onPick: (name: string) => void}) {
  return (
    <>
      <div className={styles.head} data-kind={TINT[entry.kind]} data-result={entry.kind === 'problem' ? 'bad' : undefined}>
        <div>{entry.where}</div>
        <h2 className={styles.name}>{entry.name}</h2>
      </div>
      <p className={styles.text}>{entry.text}</p>
      <dl className={styles.facts}>
        {entry.facts.map(([term, detail], i) => (
          <div key={i}>
            <dt>{term}</dt>
            <dd>{detail}</dd>
          </div>
        ))}
      </dl>
      <CodeBlock language={entry.language}>{entry.code}</CodeBlock>
      <Link className={styles.open} to={entry.to}>Open the full page</Link>
      <h3 className={styles.relatedTitle}>Used with</h3>
      <div className={styles.related}>
        {entry.related.map((name) => (
          <button type="button" key={name} onClick={() => onPick(name)}>{name}</button>
        ))}
      </div>
    </>
  );
}

export default function Lookup(): React.JSX.Element {
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState<LookupKind | 'all'>('all');
  const [picked, setPicked] = useState(LOOKUP[0].name);
  const detail = useRef<HTMLElement>(null);

  // Only the open entry renders its link, so register every link for the broken-link check.
  const links = useBrokenLinks();
  LOOKUP.forEach((e) => links.collectLink(e.to));

  useEffect(() => {
    const open = () => {
      const entry = LOOKUP.find((e) => slug(e.name) === decodeURIComponent(window.location.hash.slice(1)));
      if (!entry) return;
      setQuery('');
      setKind('all');
      setPicked(entry.name);
    };
    open();
    window.addEventListener('hashchange', open);
    return () => window.removeEventListener('hashchange', open);
  }, []);

  const hits = useMemo(() => search(query), [query]);
  const rows = hits.filter((e) => kind === 'all' || e.kind === kind);
  const current = rows.find((e) => e.name === picked) ?? rows[0];

  const pick = (name: string) => {
    setPicked(name);
    window.history.replaceState(window.history.state, '', `#${slug(name)}`);
    // On a narrow screen the entry sits above the list, out of view of the row that opened it.
    if (window.matchMedia('(max-width: 996px)').matches) detail.current?.scrollIntoView({block: 'start'});
  };

  return (
    <Layout title="Look up" description="One index of the settings, commands and common problems of Agent Actions">
      <main className={styles.page}>
        <h1 className={styles.title}>Look up a setting, a command or a problem</h1>
        <div className={styles.controls}>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search the index"
            placeholder="Try: spam, timeout, cost, retry"
          />
          <div className="g-segment" role="group" aria-label="Show">
            {KINDS.map(({id, label}) => (
              <button type="button" key={id} aria-pressed={id === kind} onClick={() => setKind(id)}>
                {label} <span>{id === 'all' ? hits.length : hits.filter((e) => e.kind === id).length}</span>
              </button>
            ))}
          </div>
        </div>
        <div className={styles.columns}>
          <section className={clsx(styles.panel, styles.list)} aria-label="Results">
            {rows.length > 0 ? (
              <ul>
                {rows.map((e) => (
                  <li key={e.name}>
                    <button type="button" data-kind={TINT[e.kind]} data-result={e.kind === 'problem' ? 'bad' : undefined} aria-pressed={e === current} onClick={() => pick(e.name)}>
                      <span className={styles.rowName}>{e.name}</span>
                      <span className={styles.rowSummary}>{e.summary}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div className={styles.empty}>
                <p>Nothing in this index matches “{query}”. The search in the header covers every page.</p>
                <button type="button" onClick={() => { setQuery(''); setKind('all'); }}>Clear the search</button>
              </div>
            )}
          </section>
          {current && (
            <article ref={detail} className={clsx(styles.panel, styles.detail)} aria-live="polite">
              <Detail
                entry={current}
                onPick={(name) => { setQuery(''); setKind('all'); pick(name); }}
              />
            </article>
          )}
        </div>
      </main>
    </Layout>
  );
}
