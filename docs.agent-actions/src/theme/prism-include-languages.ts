import type * as PrismNamespace from 'prismjs';
import includeLanguages from '@theme-original/prism-include-languages';

/** Splits the code more finely than Prism does, so that it can have the colours that VS Code gives it. */
export default function prismIncludeLanguages(Prism: typeof PrismNamespace): void {
  includeLanguages(Prism);
  // Prism colours the shell words that it knows, such as `install` but not `agac`. Colour the command of each line instead.
  Prism.languages.insertBefore('bash', 'function', {
    command: {
      pattern: /((?:^|[|;&])[ \t]*(?:\$ )?(?:\w+=\S*[ \t]+)*)[\w.][\w./-]*(?=\s|$)/m,
      lookbehind: true,
      greedy: true, // Match on the full text. Without this, ^ also matches after each token.
    },
  });
  delete Prism.languages.bash.function;

  Prism.languages.insertBefore('python', 'keyword', {
    control: /\b(?:as|assert|async|await|break|continue|elif|else|except|finally|for|from|if|import|pass|raise|return|try|while|with|yield)\b/,
  });
  // Prism leaves a YAML value without quotes as plain text.
  Prism.languages.insertBefore('yaml', 'punctuation', {
    'plain-value': {
      pattern: /(^|[\s[{,])[^\s\-[\]{},:#|>?&*!'"%@`](?:[^\n[\]{},#]*[^\s[\]{},#])?/,
      lookbehind: true,
      alias: 'string',
    },
  });
}
