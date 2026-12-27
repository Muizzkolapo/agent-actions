import type * as PrismNamespace from 'prismjs';
import includeLanguages from '@theme-original/prism-include-languages';

/** Prism colours the shell words that it knows, such as `install` but not `agac`. Colour the command of each line instead. */
export default function prismIncludeLanguages(Prism: typeof PrismNamespace): void {
  includeLanguages(Prism);
  Prism.languages.insertBefore('bash', 'function', {
    command: {
      pattern: /((?:^|[|;&])[ \t]*(?:\$ )?(?:\w+=\S*[ \t]+)*)[\w.][\w./-]*(?=\s|$)/m,
      lookbehind: true,
      greedy: true, // Match on the full text. Without this, ^ also matches after each token.
    },
  });
  delete Prism.languages.bash.function;
}
