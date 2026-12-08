/** Build the selected photocard design; deployment remains main-only. */
import {spawnSync} from 'node:child_process';
import {resolve} from 'node:path';
import {installArchiveIntro} from './archive-intro.mjs';
import {RECORDS,SOURCES,MEMBERS} from '../src/data.js';
import {validateContent} from '../src/lib.js';
const errors=validateContent(RECORDS,SOURCES,MEMBERS);
if(errors.length) throw new Error(errors.join('\n'));
const result=spawnSync(process.env.PYTHON||'python3',['scripts/build_release_home.py'],{
  cwd:resolve(import.meta.dirname,'..'),env:process.env,stdio:'inherit'
});
if(result.error) throw result.error;
if(result.status!==0) throw new Error(`Approved simple home release build failed (${result.status??result.signal})`);
if (process.env.ISEGYE_BASELINE_ONLY !== 'true' && !['refs/heads/feature/review-1st','refs/heads/feature/review-2nd'].includes(process.env.GITHUB_REF)) {
  const promotion=spawnSync(process.env.PYTHON||'python3',['scripts/promote_review_2nd.py'],{cwd:resolve(import.meta.dirname,'..'),env:process.env,stdio:'inherit'});
  if(promotion.error)throw promotion.error;
  if(promotion.status!==0)throw new Error('Accepted second-review production packaging failed');
  await installArchiveIntro(resolve(import.meta.dirname,'../dist'));
}

// User-approved album promotion follows the complete operating application.
if (process.env.ISEGYE_BASELINE_ONLY !== 'true' && !['refs/heads/feature/albums','refs/heads/feature/review-1st','refs/heads/feature/review-2nd'].includes(process.env.GITHUB_REF)) {
  const albums=spawnSync(process.env.PYTHON||'python3',['scripts/promote_albums.py'],{cwd:resolve(import.meta.dirname,'..'),env:process.env,stdio:'inherit'});
  if(albums.error)throw albums.error;
  if(albums.status!==0)throw new Error('Approved album production packaging failed');
}

// Owner-approved Playground follows albums; baseline-only builds remain unchanged.
if(process.env.ISEGYE_BASELINE_ONLY!=='true'&&!['refs/heads/feature/albums','refs/heads/feature/review-1st','refs/heads/feature/review-2nd'].includes(process.env.GITHUB_REF)){
 const playground=spawnSync(process.env.PYTHON||'python3',['scripts/promote_playground.py'],{cwd:resolve(import.meta.dirname,'..'),env:process.env,stdio:'inherit'});
 if(playground.error)throw playground.error;if(playground.status!==0)throw new Error('Approved Playground packaging failed');
}
