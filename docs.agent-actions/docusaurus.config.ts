import type {PrismTheme} from 'prism-react-renderer';
import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';
import * as fs from 'fs';
import * as path from 'path';

// Read version from pyproject.toml at build time
const pyproject = fs.readFileSync(path.resolve(__dirname, '../pyproject.toml'), 'utf-8');
const versionMatch = pyproject.match(/^version\s*=\s*"([^"]+)"/m);
const AGENT_ACTIONS_VERSION = versionMatch ? versionMatch[1] : '0.0.0';

// Graphite code colours: ink for structure, grey for values and comments. Colour marks
// a state only, so diff lines are the one place that has it. prism-react-renderer
// writes inline styles, so these cannot live in the CSS.
const graphitePrismTheme = (c: Record<'ink' | 'value' | 'comment' | 'added' | 'removed', string>): PrismTheme => ({
  plain: {color: c.ink, backgroundColor: 'transparent'},
  styles: [
    {types: ['comment', 'prolog', 'doctype', 'cdata'], style: {color: c.comment, fontStyle: 'italic'}},
    {types: ['string', 'char', 'attr-value', 'regex', 'template-string', 'punctuation', 'operator'], style: {color: c.value}},
    {types: ['keyword', 'key', 'atrule', 'property', 'tag', 'function', 'class-name'], style: {color: c.ink, fontWeight: '500'}},
    {types: ['inserted'], style: {color: c.added}},
    {types: ['deleted'], style: {color: c.removed}},
  ],
});
const lightPrismTheme = graphitePrismTheme({ink: '#18181B', value: '#52525B', comment: '#71717A', added: '#15803D', removed: '#B91C1C'});
const darkPrismTheme = graphitePrismTheme({ink: '#F4F4F5', value: '#A1A1AA', comment: '#8B8B94', added: '#4ADE80', removed: '#F87171'});

// This runs in Node.js - Don't use client-side code here (browser APIs, JSX...)

const BLOG_DESCRIPTION =
  'Essays, guides and news from the agac project: how to design LLM workflows, run them reliably and keep them cheap.';

const config: Config = {
  title: 'Agent Actions',
  tagline: 'YAML-native multi-agent DAG workflows with schema-first validation',
  favicon: 'img/favicon.svg',
  customFields: {
    agentActionsVersion: AGENT_ACTIONS_VERSION,
    blogDescription: BLOG_DESCRIPTION,
  },

  // Future flags, see https://docusaurus.io/docs/api/docusaurus-config#future
  future: {
    v4: true, // Improve compatibility with the upcoming Docusaurus v4
  },

  // Enable Mermaid diagrams
  markdown: {
    mermaid: true,
  },
  themes: [
    '@docusaurus/theme-mermaid',
    [
      '@easyops-cn/docusaurus-search-local',
      {
        hashed: true,
        indexBlog: true,
        docsRouteBasePath: '/docs',
        highlightSearchTermsOnTargetPage: true,
        searchResultLimits: 8,
        explicitSearchResultPath: true,
      },
    ],
  ],
  stylesheets: [
    {
      // agac fonts: Geist for headings and text, Geist Mono for code
      href: 'https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600;700&family=Geist+Mono:wght@400;500;600&display=swap',
      type: 'text/css',
    },
    {
      // blog essay body: Source Serif 4 (titles and code use Geist, loaded above)
      href: 'https://fonts.googleapis.com/css2?family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&display=swap',
      type: 'text/css',
    },
  ],

  // Set the production url of your site here
  url: 'https://docs.runagac.com',
  // Custom domain — baseUrl is root when using a custom domain
  baseUrl: '/',

  // GitHub pages deployment config.
  // If you aren't using GitHub pages, you don't need these.
  organizationName: 'Muizzkolapo', // Usually your GitHub org/user name.
  projectName: 'agent-actions', // Usually your repo name.

  onBrokenLinks: 'throw',
  onBrokenMarkdownLinks: 'warn',

  // Even if you don't use internationalization, you can use this field to set
  // useful metadata like html lang. For example, if your site is Chinese, you
  // may want to replace "en" with "zh-Hans".
  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  plugins: [
    // When every post is a draft, the blog plugin makes no /blog page and the
    // Blog links break the build. Serve a "no posts yet" page in its place.
    function blogPlaceholder() {
      return {
        name: 'blog-placeholder',
        async allContentLoaded({allContent, actions}) {
          const blog = allContent['docusaurus-plugin-content-blog']?.default as
            | {blogPosts: unknown[]}
            | undefined;
          if (blog && blog.blogPosts.length === 0) {
            actions.addRoute({
              path: '/blog',
              component: '@site/src/components/BlogPlaceholderPage',
              exact: true,
            });
          }
        },
      };
    },
  ],

  presets: [
    [
      'classic',
      {
        docs: {
          sidebarPath: './sidebars.ts',
          // Please change this to your repo.
          // Remove this to remove the "edit this page" links.
          editUrl:
            'https://github.com/Muizzkolapo/agent-actions/tree/main/docs.agent-actions/',
        },
        blog: {
          blogTitle: 'agac blog',
          blogDescription: BLOG_DESCRIPTION,
          blogSidebarCount: 0,
          postsPerPage: 'ALL',
          showReadingTime: true,
          feedOptions: {
            type: ['rss', 'atom'],
            xslt: true,
          },
          // Please change this to your repo.
          // Remove this to remove the "edit this page" links.
          editUrl:
            'https://github.com/Muizzkolapo/agent-actions/tree/main/docs.agent-actions/',
          // Useful options to enforce blogging best practices
          onInlineTags: 'warn',
          onInlineAuthors: 'warn',
          onUntruncatedBlogPosts: 'warn',
        },
        theme: {
          customCss: ['./src/css/custom.css', './src/css/blog.css'],
        },
      } satisfies Preset.Options,
    ],
  ],

  themeConfig: {
    // Replace with your project's social card
    image: 'img/social-card.jpg',

    // Enable light/dark mode toggle
    colorMode: {
      defaultMode: 'light',
      disableSwitch: false,
      respectPrefersColorScheme: false,
    },

    // Table of contents settings
    tableOfContents: {
      minHeadingLevel: 2,
      maxHeadingLevel: 4,
    },

    navbar: {
      title: 'agent-actions',
      logo: {
        alt: 'Agent Actions Logo',
        src: 'img/logo-mark-light.svg',
        srcDark: 'img/logo-mark-dark.svg',
      },
      items: [
        {
          type: 'docSidebar',
          sidebarId: 'docsSidebar',
          position: 'left',
          label: 'Documentation',
        },
        {to: '/lookup', label: 'Look up', position: 'left'},
        {to: '/blog', label: 'Blog', position: 'left'},
        {
          href: 'https://github.com/Muizzkolapo/agent-actions',
          label: 'GitHub',
          position: 'right',
        },
      ],
    },
    footer: {
      // 'dark' would force Infima's own colours over the theme-aware ones in custom.css.
      style: 'light',
      links: [
        {
          title: 'Docs',
          items: [
            {
              label: 'Quick Start',
              to: '/docs/',
            },
            {
              label: 'Key Concepts',
              to: '/docs/tutorials/concepts',
            },
            {
              label: 'Design Patterns',
              to: '/docs/guides/design-patterns',
            },
            {
              label: 'Look up',
              to: '/lookup',
            },
            {
              label: 'CLI Reference',
              to: '/docs/reference/cli',
            },
          ],
        },
        {
          title: 'Project',
          items: [
            {
              label: 'Blog',
              to: '/blog',
            },
            {
              label: 'GitHub',
              href: 'https://github.com/Muizzkolapo/agent-actions',
            },
            {
              label: 'Issues',
              href: 'https://github.com/Muizzkolapo/agent-actions/issues',
            },
            {
              label: 'Changelog',
              href: 'https://github.com/Muizzkolapo/agent-actions/blob/main/CHANGELOG.md',
            },
          ],
        },
        {
          title: 'Community',
          items: [
            {
              label: 'Contributing',
              href: 'https://github.com/Muizzkolapo/agent-actions/blob/main/CONTRIBUTING.md',
            },
          ],
        },
      ],
      copyright: `Copyright © ${new Date().getFullYear()} Agent Actions.`,
    },
    prism: {
      theme: lightPrismTheme,
      darkTheme: darkPrismTheme,
      // Load full grammars for languages where prism-react-renderer's built-in
      // subset misses tokens (e.g. bash comments after blank lines)
      additionalLanguages: ['bash', 'python', 'json', 'yaml', 'toml', 'diff'],
    },
    mermaid: {
      theme: {
        light: 'neutral',
        dark: 'dark',
      },
      options: {
        fontFamily: '"Geist", system-ui, sans-serif',
        fontSize: 15,
        flowchart: {
          curve: 'basis',
          padding: 20,
          nodeSpacing: 60,
          rankSpacing: 60,
          htmlLabels: true,
          useMaxWidth: false,
        },
      },
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
