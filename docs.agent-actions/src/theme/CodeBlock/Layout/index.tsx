/**
 * Swizzled: @theme/CodeBlock/Layout
 *
 * Puts the language and a copy button beside the code. A block with a title gets a row for it above the code.
 * A single command shows a prompt, which is not part of the copied text.
 * The Docusaurus title, highlighting and line highlighting work as usual.
 */
import React, {
  useCallback,
  useState,
  useRef,
  useEffect,
  type ReactNode,
} from 'react';
import clsx from 'clsx';
import {translate} from '@docusaurus/Translate';
import {useCodeBlockContext} from '@docusaurus/theme-common/internal';
import Container from '@theme/CodeBlock/Container';
import Content from '@theme/CodeBlock/Content';
import type {Props} from '@theme/CodeBlock/Layout';

/* The names that authors write for one language. An empty name shows no label. */
const LANG_LABELS: Record<string, string> = {
  sh: 'bash', shell: 'bash', zsh: 'bash', yml: 'yaml', py: 'python', ts: 'typescript', js: 'javascript',
  md: 'markdown', jinja2: 'jinja', jsonl: 'json', text: '', txt: '', plaintext: '',
};

/* ── copy button ── */
async function copyToClipboard(text: string) {
  if (navigator.clipboard) {
    return navigator.clipboard.writeText(text);
  }
  const {default: copy} = await import('copy-text-to-clipboard');
  return copy(text);
}

function CopyButton(): ReactNode {
  const {
    metadata: {code},
  } = useCodeBlockContext();
  const [isCopied, setIsCopied] = useState(false);
  const copyTimeout = useRef<number | undefined>(undefined);

  const handleCopy = useCallback(() => {
    copyToClipboard(code).then(() => {
      setIsCopied(true);
      copyTimeout.current = window.setTimeout(() => {
        setIsCopied(false);
      }, 1000);
    });
  }, [code]);

  useEffect(() => () => window.clearTimeout(copyTimeout.current), []);

  const label = isCopied
    ? translate({id: 'theme.CodeBlock.copied', message: 'Copied'})
    : translate({id: 'theme.CodeBlock.copy', message: 'Copy'});

  return (
    <button
      type="button"
      className={clsx('cb-copy', isCopied && 'cb-copy--done')}
      onClick={handleCopy}
      title={label}
      aria-label={label}>
      {isCopied ? (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="20 6 9 17 4 12" />
        </svg>
      ) : (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
        </svg>
      )}
    </button>
  );
}

export default function CodeBlockLayout({className}: Props): ReactNode {
  const {metadata} = useCodeBlockContext();
  const {language, title, code} = metadata;
  const label = LANG_LABELS[language] ?? language;
  const isCommand = label === 'bash' && /^[^#$\n][^\n]*$/.test(code.trim());

  return (
    <Container
      as="div"
      className={clsx(className, metadata.className, 'cb-instrument', isCommand && 'cb-command')}>
      {title && <div className="cb-title">{title}</div>}
      <div className="cb-row">
        <Content />
        <div className="cb-side">
          {label && !isCommand && <span className="cb-lang">{label}</span>}
          <CopyButton />
        </div>
      </div>
    </Container>
  );
}
