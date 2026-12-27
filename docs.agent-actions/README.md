# Website

This website is built using [Docusaurus](https://docusaurus.io/), a modern static website generator.

## Installation

```bash
npm install
```

## Local Development

```bash
npm start
```

This command starts a local development server and opens up a browser window. Most changes are reflected live without having to restart the server.

## Build

```bash
npm run build
```

This command generates static content into the `build` directory and can be served using any static contents hosting service.

## Style

The site is ink on white, with three colours. Each colour has one meaning on every page:

| Colour | Token | Meaning | Used for |
|--------|-------|---------|----------|
| Teal | `--k-teal`, `--g-link` for text | What you write or choose | Models, settings, links, the open item |
| Yellow | `--k-yellow` | What runs | Tools, commands, and warning notes |
| Red | `--k-red` | What needs a person | Reviews, problems, and danger notes |

- Do not add a colour. If a new thing does not fit a meaning, use ink or grey.
- Do not write a colour value in a component. Set `data-kind` on the element, or use a token. The tokens are at the top of `src/css/custom.css`.
- In a Mermaid diagram, use `fill:#07565f,color:#ffffff` for a model and `fill:#ffbe0b,color:#0f1f1e` for a tool. Mermaid cannot read the tokens.
- Use ink (`--g-text`) for headings and names, `--g-body` for text to read, `--g-text-2` for labels, and `--g-text-3` for hints.
- Use weight 400 to read, 500 to click or to name, and 600 for a heading. Do not use another weight.
- Code blocks have their own soft colours, the `--c-*` tokens: plum for keys and keywords, brown for strings and numbers, and rust for commands and functions. Do not use these colours outside code. Give a block a `title` only when the file name helps the reader.
- Use one size for each part: 44px high controls (`--g-control`) with `--g-r-md` corners, panels with `--g-r-lg` corners, 1px borders, and 1200px of content on full-width pages.

## Look up page

The index at `/lookup` reads its entries from `src/data/lookup.ts`. When you add or change a setting, a command or a common error in the docs, update its entry there. Each entry links to a docs page. The build fails if that page does not exist.

## Blog

The blog is at `/blog` (https://docs.runagac.com/blog). Its pages use their own essay type, with the colours of the docs. The styles are in `src/css/blog.css`, and each rule applies only to blog pages (`html.blog-wrapper`), so the docs pages do not change.

### Write a post

1. Make a folder `blog/YYYY-MM-DD-<slug>/` and put the post in `index.md` in it. Put the images of the post in `static/img/blog/<slug>/`.
2. Start the file with front matter:

   ```yaml
   ---
   title: "The title of the post"
   slug: my-post                # the URL is /blog/my-post
   date: 2026-12-01T09:00:00Z
   authors: [muizz]             # a key in blog/authors.yml
   tags: [design]               # keys in blog/tags.yml
   description: "One or two sentences. The index and the post header show this text."
   ---
   ```

3. Put `{/* truncate */}` after the first paragraph. Posts are MDX, so `<!-- truncate -->` does not work.
4. To give a heading a fixed anchor, write `## Heading {/* #my-anchor */}`. The site runs with the Docusaurus v4 flags, so the `{#my-anchor}` syntax fails the build.
5. Run `npm run build`. The build fails on a broken link.
6. To keep a post unpublished, add `draft: true` to its front matter. `npm start` shows drafts, but `npm run build` and the live site do not. When every post is a draft, `/blog` shows a "No posts yet" page (the `blog-placeholder` plugin in `docusaurus.config.ts`), so the Blog links still work. To publish the post, remove `draft: true`.
7. Merge the post to `main`. The `docs-deploy.yml` workflow publishes it.

To add an author, add an entry to `blog/authors.yml`. To add a tag, add an entry to `blog/tags.yml`. The build warns about an author or a tag that is not in these files.

### Write a series

A series is a group of posts that the blog shows as parts.

1. Add the series to `src/data/blogSeries.ts`: its title, kicker, lede and parts. Give each published part its permalink. A part with no permalink shows as not yet published, with its `status` text.
2. In the front matter of each post in the series, add `series: <series id>` and `series_part: <number>`.

A post in a series gets the essay header: the series and the part number, the title, the byline, the description and the list of parts. The blog index features the series of the newest post in its hero band, and links to each topic (tag) of the posts.

## Deployment

Using SSH:

```bash
USE_SSH=true npm run deploy
```

Not using SSH:

```bash
GIT_USER=<Your GitHub username> npm run deploy
```

If you are using GitHub pages for hosting, this command is a convenient way to build the website and push to the `gh-pages` branch.
