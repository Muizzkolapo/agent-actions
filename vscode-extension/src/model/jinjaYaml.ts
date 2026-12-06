/**
 * When a workflow file belongs to the YAML + Jinja language instead of plain YAML.
 *
 * agac renders a workflow file through Jinja before it parses the YAML, so a file
 * with `{% ... %}` lines is not valid YAML until rendered. Left as `yaml`, the YAML
 * extension reports every line after the first tag as a syntax error. The language
 * server checks the rendered text, so moving these files off `yaml` loses nothing.
 */

import * as path from 'node:path';

export const JINJA_YAML_LANGUAGE = 'agac-yaml';

/** The workflow files agac renders, as globs. `isWorkflowYamlPath` matches the same files. */
export const WORKFLOW_CONFIG_GLOBS = ['**/agent_config/**/*.yml', '**/agent_config/**/*.yaml'];

const YAML_EXTENSIONS = new Set(['.yml', '.yaml']);

export function isWorkflowYamlPath(fsPath: string): boolean {
    // Split on both separators: `path` only knows the host's, and URIs carry either.
    const parts = fsPath.split(/[\\/]/);
    const fileName = parts.pop() ?? '';
    // Case-sensitive, as the `*.yml` globs of the document selectors are.
    if (!YAML_EXTENSIONS.has(path.extname(fileName))) {
        return false;
    }
    return parts.includes('agent_config');
}

/**
 * Statement and comment tags, and an unquoted `{{ ... }}`: a value, a list item or a
 * flow collection entry. A quoted `{{ ... }}` is valid YAML, and workflow files use it
 * inside prompt strings. A `{{` that starts a block-scalar or comment line also counts:
 * agac renders the whole file, so it is Jinja there too.
 */
export function usesJinjaTags(text: string): boolean {
    return /\{%|\{#|(^\s*|:\s+|-\s+|[[,{]\s*)\{\{/m.test(text);
}

/** `getText` runs only for a yaml workflow file, so other documents are not copied. */
export function shouldUseJinjaYaml(languageId: string, fsPath: string, getText: () => string): boolean {
    return languageId === 'yaml' && isWorkflowYamlPath(fsPath) && usesJinjaTags(getText());
}

/** A file this extension switched, saved again with no Jinja left, goes back to `yaml`. */
export function shouldUseYamlAgain(languageId: string, fsPath: string, getText: () => string): boolean {
    return languageId === JINJA_YAML_LANGUAGE && isWorkflowYamlPath(fsPath) && !usesJinjaTags(getText());
}
