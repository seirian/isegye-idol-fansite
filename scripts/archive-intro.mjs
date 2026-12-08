import {access, appendFile, readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';

const oldBoot = '<div id="app"><p class="boot">팬 아카이브를 열고 있습니다.</p></div>';
const art = 'assets/isegye-group-hero.webp';

export async function installArchiveIntro(out) {
  const page = join(out, 'index.html');
  const styles = join(out, 'src', 'styles.css');
  const [html, fragment, css] = await Promise.all([
    readFile(page, 'utf8'), readFile(new URL('../site/archive-intro.html', import.meta.url), 'utf8'),
    readFile(new URL('../site/archive-intro.css', import.meta.url), 'utf8'), access(join(out, art)), access(styles),
  ]);
  if (html.split(oldBoot).length !== 2 || html.split('</head>').length !== 2) {
    throw new Error('Unexpected archive entry markup; refusing to replace a different page');
  }
  // The preload URL is relative to index.html; the matching CSS URL is relative to src/styles.css.
  const next = html.replace('</head>', `<link rel="preload" as="image" type="image/webp" href="${art}">\n</head>`)
    .replace(oldBoot, () => fragment.trim());
  await appendFile(styles, '\n' + css);
  await writeFile(page, next);
}
