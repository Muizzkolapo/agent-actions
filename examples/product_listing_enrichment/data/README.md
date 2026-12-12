# The product_listing_enrichment data

This folder tells where the products of `product_listing_enrichment` come from, and where
their golden records come from.

## The source

The [Shopify product catalogue](https://huggingface.co/datasets/nvidia/Shopify-product-catalogue-8k)
of NVIDIA (Apache-2.0), revision `2bc8c6c4b6ebd27b880b0cba519cb45d09867045`, file
`data/train-00000-of-00004.parquet`. It holds 8,000 products from Shopify shops. Each
product has a title, a description, an image, 8 or 9 candidate categories of the Shopify
product taxonomy, and its ground truth brand and category.

`build_products.py` builds every file again from the source, and checks the source by
its sha256. Its docstring gives the commands. The example does not use the images.

## The products

`agent_workflow/product_listing_enrichment/agent_io/staging/products.json` holds 12
products. A person picked English products from 10 top-level categories, whose brand
label is in the title or the description, and whose golden category fits the product.
Each product keeps its title, its description and its candidate categories as the source
gives them.

## The golden records

`seed_data/golden_products.json` gives each product the brand and the category of the
source. The brand label of the source is sometimes longer than the text: "Delta Faucet"
for a text that names "Delta". Such a record lists the name of the text in
`brand_aliases`, and `golden_check` counts a brand as a match when it is the label or an
alias. A part of a name, such as "Bulk" for "BULK BUYS", is not a match. It is a tool, and it is the only action that reads the file: no prompt
sees it.
