import { readFile, writeFile } from 'node:fs/promises';
import { stripTypeScriptTypes } from 'node:module';

for (const name of ['agents', 'phase1']) {
  const source = await readFile(new URL('./src/'+name+'.ts', import.meta.url), 'utf8');
  await writeFile(new URL('./dist/'+name+'.js', import.meta.url),
    '// Generated from src/'+name+'.ts by node build-phase1.mjs\n' + stripTypeScriptTypes(source));
}
