/**
 * Swizzled: @theme/BlogListPage
 *
 * The blog index as an essay journal: a hero band that features each series
 * on the page, then one row per post.
 */
import React, {type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import {PageMetadata, HtmlClassNameProvider, ThemeClassNames} from '@docusaurus/theme-common';
import {useDateTimeFormat} from '@docusaurus/theme-common/internal';
import Layout from '@theme/Layout';
import BlogListPaginator from '@theme/BlogListPaginator';
import SearchMetadata from '@theme/SearchMetadata';
import BlogListPageStructuredData from '@theme/BlogListPage/StructuredData';
import type {Props} from '@theme/BlogListPage';
import BlogSeriesList from '@site/src/components/BlogSeriesList';
import {blogSeries, seriesOf} from '@site/src/data/blogSeries';

function BlogListPageMetadata({metadata}: Props): ReactNode {
  const {
    siteConfig: {title: siteTitle},
  } = useDocusaurusContext();
  const {blogDescription, blogTitle, permalink} = metadata;
  const title = permalink === '/' ? siteTitle : blogTitle;
  return (
    <>
      <PageMetadata title={title} description={blogDescription} />
      <SearchMetadata tag="blog_posts_list" />
    </>
  );
}

function BlogListPageContent({metadata, items}: Props): ReactNode {
  const dateFormat = useDateTimeFormat({day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'});
  const posts = items.map(({content}) => content.metadata);
  const topics = [...new Map(posts.flatMap((p) => p.tags).map((t) => [t.permalink, t])).values()];
  // Feature only the series of the newest post that is in one; the rest are in the list.
  const seriesIds = [
    ...new Set(
      posts
        .map((p) => p.frontMatter as Record<string, unknown>)
        .filter((fm) => seriesOf(fm))
        .map((fm) => fm.series as string),
    ),
  ].slice(0, 1);

  return (
    <Layout>
      <header className="agac-band agac-blog-hero">
        <div className="agac-blog-hero__in">
          <div>
            <p className="agac-kicker">agent-actions</p>
            <h1>The agac blog</h1>
            <p className="agac-lede">{metadata.blogDescription}</p>
            {topics.length > 0 && (
              <nav className="agac-topics" aria-label="Topics">
                <span>Topics</span>
                <ul>
                  {topics.map((t) => (
                    <li key={t.permalink}>
                      <Link to={t.permalink}>{t.label}</Link>
                    </li>
                  ))}
                </ul>
              </nav>
            )}
          </div>
          {seriesIds.map((id) => {
            const series = blogSeries[id];
            return (
              <section key={id} className="agac-featured" aria-labelledby={`series-${id}`}>
                <p className="agac-kicker">Featured · {series.kicker}</p>
                <h2 id={`series-${id}`}>{series.title}</h2>
                <p>{series.lede}</p>
                <BlogSeriesList series={series} />
              </section>
            );
          })}
        </div>
      </header>

      <main className="agac-band agac-blog-posts">
        <h2 className="agac-section-label">All posts</h2>
        <ul className="agac-post-rows">
          {posts.map((post) => {
            const found = seriesOf(post.frontMatter as Record<string, unknown>);
            return (
              <li key={post.permalink}>
                <Link to={post.permalink} className="agac-post-row">
                  <time dateTime={post.date}>{dateFormat.format(new Date(post.date))}</time>
                  <div>
                    {found && (
                      <p className="agac-post-row__series">
                        {found.series.title} · Part {found.part}
                      </p>
                    )}
                    <h3>{post.title}</h3>
                    {post.description && <p className="agac-post-row__desc">{post.description}</p>}
                  </div>
                  <span className={clsx('agac-post-row__time')}>
                    {post.readingTime ? `${Math.ceil(post.readingTime)} min read` : ''}
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
        <BlogListPaginator metadata={metadata} />
      </main>
    </Layout>
  );
}

export default function BlogListPage(props: Props): ReactNode {
  return (
    <HtmlClassNameProvider className={clsx(ThemeClassNames.wrapper.blogPages, ThemeClassNames.page.blogListPage)}>
      <BlogListPageMetadata {...props} />
      <BlogListPageStructuredData {...props} />
      <BlogListPageContent {...props} />
    </HtmlClassNameProvider>
  );
}
