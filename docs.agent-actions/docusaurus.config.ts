import type {PrismTheme} from 'prism-react-renderer';
import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';
import * as fs from 'fs';
import * as path from 'path';

// Read version from pyproject.toml at build time
const pyproject = fs.readFileSync(path.resolve(__dirname, '../pyproject.toml'), 'utf-8');
const versionMatch = pyproject.match(/^version\s*=\s*"([^"]+)"/m);
const AGENT_ACTIONS_VERSION = versionMatch ? versionMatch[1] : '0.0.0';

// Code palette from the Task Decomposition slide deck's code windows.
// Each token type uses a distinct hue so they're visually separable at a glance.
// prism-react-renderer applies inline styles, so CSS overrides don't work.
const agacPrismTheme: PrismTheme = {
  plain: {
    color: '#E4E6EB',           // the slide deck's code window text
    backgroundColor: '#1B1D23',
  },
  styles: [
    { types: ['comment', 'prolog', 'doctype', 'cdata'], style: { color: '#7C838F', fontStyle: 'italic' as const } },
    { types: ['keyword', 'boolean', 'important'], style: { color: '#FF7AA5' } },   // raspberry — keywords
    { types: ['string', 'char', 'attr-value', 'regex', 'template-string', 'inserted', 'selector'], style: { color: '#A6E3A1' } },  // soft green — strings
    { types: ['number'], style: { color: '#8AB4FF' } },
    { types: ['function', 'builtin'], style: { color: '#C9A0FF' } },
    { types: ['class-name', 'maybe-class-name', 'tag'], style: { color: '#F5C27A' } },
    { types: ['punctuation', 'operator', 'symbol'], style: { color: '#7C838F' } },
    { types: ['property', 'attr-name', 'variable', 'parameter', 'constant', 'atrule', 'key'], style: { color: '#5FD7C7' } },  // teal — keys (YAML keys are 'atrule'), as on the slides
    { types: ['deleted'], style: { color: '#FF6B7A' } },
    { types: ['changed'], style: { color: '#F5C27A' } },
  ],
};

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
      // Light-first, as in the slide deck; dark follows the deck's dark slides.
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
        {to: '/blog', label: 'Blog', position: 'left'},
        {
          href: 'https://github.com/Muizzkolapo/agent-actions',
          label: 'GitHub',
          position: 'right',
        },
      ],
    },
    footer: {
      /* style: 'light' — footer colors are fully controlled by custom.css
         using theme-aware CSS vars. Avoid 'dark' which injects Infima's
         forced-dark overrides that collide with our custom tokens. */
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
      // Both themes use the agac instrument palette — code blocks are always-dark
      theme: agacPrismTheme,
      darkTheme: agacPrismTheme,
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
