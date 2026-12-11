# API

## Error 401 and API keys

A 401 error means that the request has no valid API key. Create a key under Settings >
API keys, and send it in the Authorization header as "Bearer <key>". A deleted or rotated
key gives a 401 error at once. You can make a separate key for each environment.

## Rate limits and your usage

Each account can send 600 requests in each minute. A request above the limit gets a 429
error with a Retry-After header. The Usage page shows your requests for each day and each
key.
