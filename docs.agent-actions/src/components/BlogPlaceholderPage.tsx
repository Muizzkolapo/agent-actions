import React, {type ReactNode} from 'react';
import clsx from 'clsx';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import {PageMetadata, HtmlClassNameProvider, ThemeClassNames} from '@docusaurus/theme-common';
import Layout from '@theme/Layout';

export default function BlogPlaceholderPage(): ReactNode {
  const {siteConfig} = useDocusaurusContext();
  const description = siteConfig.customFields?.blogDescription as string;
  return (
    <HtmlClassNameProvider className={clsx(ThemeClassNames.wrapper.blogPages, ThemeClassNames.page.blogListPage)}>
      <PageMetadata title="agac blog" description={description} />
      <Layout>
        <header className="agac-band agac-blog-hero">
          <div className="agac-blog-hero__in">
            <div>
              <p className="agac-kicker">agent-actions</p>
              <h1>The agac blog</h1>
              <p className="agac-lede">{description}</p>
            </div>
          </div>
        </header>
        <main className="agac-band agac-blog-posts">
          <h2 className="agac-section-label">All posts</h2>
          <p className="agac-empty">No posts yet. The first essays are on their way.</p>
        </main>
      </Layout>
    </HtmlClassNameProvider>
  );
}
