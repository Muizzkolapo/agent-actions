/**
 * Moves workflow files that use Jinja tags from `yaml` to the YAML + Jinja language,
 * so the YAML extension stops reporting the tags as syntax errors.
 */

import * as vscode from 'vscode';

import { JINJA_YAML_LANGUAGE, shouldUseJinjaYaml, shouldUseYamlAgain } from './model/jinjaYaml';
import { logger } from './utils/logger';

export function registerJinjaYamlLanguage(context: vscode.ExtensionContext): void {
    // A file switched once and then set back to YAML by hand keeps the user's choice
    // while it stays open.
    const switched = new Set<string>();

    const consider = (document: vscode.TextDocument): void => {
        const key = document.uri.toString();
        if (document.uri.scheme !== 'file' || switched.has(key)) {
            return;
        }
        if (!shouldUseJinjaYaml(document.languageId, document.uri.fsPath, () => document.getText())) {
            return;
        }
        switched.add(key);
        vscode.languages.setTextDocumentLanguage(document, JINJA_YAML_LANGUAGE).then(undefined, (err: unknown) => {
            switched.delete(key);
            logger.warn(`Could not set ${JINJA_YAML_LANGUAGE} on ${document.uri.fsPath}: ${String(err)}`);
        });
    };

    const revertIfPlain = (document: vscode.TextDocument): void => {
        const key = document.uri.toString();
        if (!switched.has(key) || !shouldUseYamlAgain(document.languageId, document.uri.fsPath, () => document.getText())) {
            return;
        }
        switched.delete(key);
        vscode.languages.setTextDocumentLanguage(document, 'yaml').then(undefined, (err: unknown) => {
            logger.warn(`Could not set yaml on ${document.uri.fsPath}: ${String(err)}`);
        });
    };

    // A language change closes the document and opens it again at once, so only forget
    // a file once no document for it is left open.
    const forgetIfClosed = (document: vscode.TextDocument): void => {
        const key = document.uri.toString();
        setTimeout(() => {
            if (!vscode.workspace.textDocuments.some((open) => open.uri.toString() === key)) {
                switched.delete(key);
            }
        }, 0);
    };

    vscode.workspace.textDocuments.forEach(consider);
    context.subscriptions.push(
        vscode.workspace.onDidOpenTextDocument(consider),
        vscode.workspace.onDidSaveTextDocument((document) => {
            revertIfPlain(document);
            consider(document);
        }),
        vscode.workspace.onDidCloseTextDocument(forgetIfClosed)
    );
}
