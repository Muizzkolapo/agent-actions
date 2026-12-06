import { strict as assert } from 'node:assert';
import { describe, it } from 'node:test';

import { isWorkflowYamlPath, shouldUseJinjaYaml, shouldUseYamlAgain, usesJinjaTags } from './jinjaYaml';

const CONFIG = '/proj/agent_workflow/ql_compact/agent_config/ql_compact.yml';

describe('isWorkflowYamlPath', () => {
    it('accepts YAML under agent_config', () => {
        assert.equal(isWorkflowYamlPath(CONFIG), true);
        assert.equal(isWorkflowYamlPath('/proj/agent_workflow/wf/agent_config/sub/wf.yaml'), true);
        assert.equal(isWorkflowYamlPath('C:\\proj\\agent_config\\wf.yml'), true);
    });

    it('rejects other folders and other extensions', () => {
        assert.equal(isWorkflowYamlPath('/proj/schema/wf/action.yml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_workflow/wf/exam_template/page.yml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_workflow/wf/defaults.yaml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config_old/wf.yml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config/wf.md'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config/wf.YML'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config/templates/x.jinja2'), false);
    });
});

describe('usesJinjaTags', () => {
    it('finds statement and comment tags', () => {
        assert.equal(usesJinjaTags("{% from 'x.jinja2' import y %}\nname: wf\n"), true);
        assert.equal(usesJinjaTags('name: wf\n{# note #}\n'), true);
    });

    it('finds an unquoted expression value or list item', () => {
        assert.equal(usesJinjaTags('defaults:\n  model_name: {{ profiles[profile].model }}\n'), true);
        assert.equal(usesJinjaTags('items:\n  - {{ item }}\n'), true);
        assert.equal(usesJinjaTags('{{ header }}\nname: wf\n'), true);
        assert.equal(usesJinjaTags('models: [{{ primary }}, {{ fallback }}]\n'), true);
        assert.equal(usesJinjaTags('opts: {k: {{ v }}}\n'), true);
    });

    it('ignores quoted expressions and plain YAML', () => {
        assert.equal(usesJinjaTags('prompt: "Hello {{ name }}"\n'), false);
        assert.equal(usesJinjaTags("prompt: '{{ name }}'\n"), false);
        assert.equal(usesJinjaTags('name: wf\nactions: []\n'), false);
    });
});

describe('shouldUseJinjaYaml', () => {
    const jinja = () => "{% set x = 1 %}\nname: wf\n";

    it('switches a yaml workflow file that uses tags', () => {
        assert.equal(shouldUseJinjaYaml('yaml', CONFIG, jinja), true);
    });

    it('reads the text only for a yaml workflow file', () => {
        const fail = (): string => {
            throw new Error('text read');
        };
        assert.equal(shouldUseJinjaYaml('json', CONFIG, fail), false);
        assert.equal(shouldUseJinjaYaml('yaml', '/proj/logs/run.yml', fail), false);
    });

    it('leaves other languages, paths and plain files alone', () => {
        assert.equal(shouldUseJinjaYaml('agac-yaml', CONFIG, jinja), false);
        assert.equal(shouldUseJinjaYaml('plaintext', CONFIG, jinja), false);
        assert.equal(shouldUseJinjaYaml('yaml', '/proj/schema/a.yml', jinja), false);
        assert.equal(shouldUseJinjaYaml('yaml', CONFIG, () => 'name: wf\n'), false);
    });
});

describe('shouldUseYamlAgain', () => {
    it('reverts a switched workflow file with no Jinja left', () => {
        assert.equal(shouldUseYamlAgain('agac-yaml', CONFIG, () => 'name: wf\n'), true);
    });

    it('keeps a file that still uses Jinja, and leaves yaml files alone', () => {
        assert.equal(shouldUseYamlAgain('agac-yaml', CONFIG, () => '{% set x = 1 %}\n'), false);
        assert.equal(shouldUseYamlAgain('yaml', CONFIG, () => 'name: wf\n'), false);
    });
});
