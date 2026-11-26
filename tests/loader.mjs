import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const projectRootURL = new URL('../', import.meta.url).href;

export async function resolve(specifier, context, nextResolve) {
  let targetSpecifier = specifier;

  if (specifier.startsWith('@/')) {
    targetSpecifier = new URL(specifier.slice(2), projectRootURL).href;
  }

  try {
    return await nextResolve(targetSpecifier, context);
  } catch (err) {
    if (
      err.code === 'ERR_MODULE_NOT_FOUND' ||
      err.code === 'ERR_UNSUPPORTED_DIR_IMPORT'
    ) {
      if (
        targetSpecifier.startsWith('file:') ||
        targetSpecifier.startsWith('./') ||
        targetSpecifier.startsWith('../')
      ) {
        for (const ext of ['.ts', '.tsx', '.js', '/index.ts', '/index.tsx', '/index.js']) {
          try {
            return await nextResolve(targetSpecifier + ext, context);
          } catch {}
        }
      } else if (targetSpecifier.startsWith('next/') && !targetSpecifier.endsWith('.js')) {
        try {
          return await nextResolve(targetSpecifier + '.js', context);
        } catch {}
      }
    }
    throw err;
  }
}

export async function load(url, context, nextLoad) {
  if (
    (url.endsWith('.tsx') || url.endsWith('.ts')) &&
    !url.endsWith('.d.ts') &&
    !url.includes('node_modules')
  ) {
    const filePath = fileURLToPath(url);
    const content = await readFile(filePath, 'utf-8');
    const transpiled = ts.transpileModule(content, {
      compilerOptions: {
        jsx: ts.JsxEmit.React,
        module: ts.ModuleKind.ESNext,
        target: ts.ScriptTarget.ES2022,
      },
    });

    return {
      format: 'module',
      shortCircuit: true,
      source: transpiled.outputText,
    };
  }
  return nextLoad(url, context);
}
