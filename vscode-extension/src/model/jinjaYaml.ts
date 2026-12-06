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

const WORKFLOW_FOLDERS = new Set(['agent_config', 'agent_workflow']);
const YAML_EXTENSIONS = new Set(['.yml', '.yaml']);

/** A YAML file anywhere under an `agent_config/` or `agent_workflow/` folder. */
export function isWorkflowYamlPath(fsPath: string): boolean {
    // Split on both separators: `path` only knows the host's, and URIs carry either.
    const parts = fsPath.split(/[\\/]/);
    const fileName = parts.pop() ?? '';
    if (!YAML_EXTENSIONS.has(path.extname(fileName).toLowerCase())) {
        return false;
    }
    return parts.some((folder) => WORKFLOW_FOLDERS.has(folder));
}

/**
 * Statement and comment tags only. `{{ ... }}` alone is left out: quoted, it is
 * valid YAML, and workflow files use it inside prompt strings.
 */
export function usesJinjaTags(text: string): boolean {
    return /\{%|\{#/.test(text);
}

export function shouldUseJinjaYaml(languageId: string, fsPath: string, text: string): boolean {
    return languageId === 'yaml' && isWorkflowYamlPath(fsPath) && usesJinjaTags(text);
}
