/**
 * Swizzled: @theme/BlogPostItem/Header
 *
 * On a post page, a post in a series gets the essay header: the series and
 * part as a kicker, the title, a byline, the description as a lede and the
 * list of parts. Every other place keeps the default header.
 */
import React, {type ReactNode} from 'react';
import {useBlogPost} from '@docusaurus/plugin-content-blog/client';
import {useDateTimeFormat} from '@docusaurus/theme-common/internal';
import BlogPostItemHeaderTitle from '@theme/BlogPostItem/Header/Title';
import BlogPostItemHeaderInfo from '@theme/BlogPostItem/Header/Info';
import BlogPostItemHeaderAuthors from '@theme/BlogPostItem/Header/Authors';
import BlogSeriesList from '@site/src/components/BlogSeriesList';
import {seriesOf} from '@site/src/data/blogSeries';

function EssayHeader(): ReactNode {
  const {metadata} = useBlogPost();
  const {title, description, date, readingTime, authors, frontMatter} = metadata;
  const found = seriesOf(frontMatter as Record<string, unknown>)!;
  const dateFormat = useDateTimeFormat({day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC'});
  const byline = [
    authors.length > 0 ? `By ${authors.map((a) => a.name).join(', ')}` : null,
    dateFormat.format(new Date(date)),
    readingTime ? `${Math.ceil(readingTime)} min read` : null,
  ].filter(Boolean);

  return (
    <header className="agac-essay-head">
      <p className="agac-kicker">
        {found.series.title} · Part {found.part} of {found.series.parts.length}
      </p>
      <h1>{title}</h1>
      <p className="agac-byline">
        <time dateTime={date}>{byline.join(' · ')}</time>
      </p>
      {description && <p className="agac-lede">{description}</p>}
      <BlogSeriesList series={found.series} current={found.part} />
    </header>
  );
}

export default function BlogPostItemHeader(): ReactNode {
  const {metadata, isBlogPostPage} = useBlogPost();
  if (isBlogPostPage && seriesOf(metadata.frontMatter as Record<string, unknown>)) {
    return <EssayHeader />;
  }
  return (
    <header>
      <BlogPostItemHeaderTitle />
      <BlogPostItemHeaderInfo />
      <BlogPostItemHeaderAuthors />
    </header>
  );
}
