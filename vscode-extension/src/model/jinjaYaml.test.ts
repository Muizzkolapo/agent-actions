import { strict as assert } from 'node:assert';
import { describe, it } from 'node:test';

import { isWorkflowYamlPath, shouldUseJinjaYaml, usesJinjaTags } from './jinjaYaml';

const CONFIG = '/proj/agent_workflow/ql_compact/agent_config/ql_compact.yml';

describe('isWorkflowYamlPath', () => {
    it('accepts YAML under agent_config or agent_workflow', () => {
        assert.equal(isWorkflowYamlPath(CONFIG), true);
        assert.equal(isWorkflowYamlPath('/proj/agent_workflow/wf/defaults.yaml'), true);
        assert.equal(isWorkflowYamlPath('C:\\proj\\agent_config\\wf.YML'), true);
    });

    it('rejects other folders and other extensions', () => {
        assert.equal(isWorkflowYamlPath('/proj/schema/wf/action.yml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config_old/wf.yml'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config/wf.md'), false);
        assert.equal(isWorkflowYamlPath('/proj/agent_config/templates/x.jinja2'), false);
    });
});

describe('usesJinjaTags', () => {
    it('finds statement and comment tags', () => {
        assert.equal(usesJinjaTags("{% from 'x.jinja2' import y %}\nname: wf\n"), true);
        assert.equal(usesJinjaTags('name: wf\n{# note #}\n'), true);
    });

    it('ignores expressions and plain YAML', () => {
        assert.equal(usesJinjaTags('prompt: "Hello {{ name }}"\n'), false);
        assert.equal(usesJinjaTags('name: wf\nactions: []\n'), false);
    });
});

describe('shouldUseJinjaYaml', () => {
    const jinja = "{% set x = 1 %}\nname: wf\n";

    it('switches a yaml workflow file that uses tags', () => {
        assert.equal(shouldUseJinjaYaml('yaml', CONFIG, jinja), true);
    });

    it('leaves other languages, paths and plain files alone', () => {
        assert.equal(shouldUseJinjaYaml('agac-yaml', CONFIG, jinja), false);
        assert.equal(shouldUseJinjaYaml('plaintext', CONFIG, jinja), false);
        assert.equal(shouldUseJinjaYaml('yaml', '/proj/schema/a.yml', jinja), false);
        assert.equal(shouldUseJinjaYaml('yaml', CONFIG, 'name: wf\n'), false);
    });
});
