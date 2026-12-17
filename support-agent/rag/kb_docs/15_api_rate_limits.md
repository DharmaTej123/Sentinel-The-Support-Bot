---
title: API rate limits
category: technical
---
The Cloudnest API enforces rate limits per API key: 100 requests/minute on Pro, 500 requests/minute on Team, and custom limits on Enterprise. Exceeding the limit returns a 429 status code with a Retry-After header indicating how many seconds to wait. Bulk operations (e.g. syncing thousands of files) should use the batch endpoints rather than looping individual calls, both to avoid rate limits and for significantly better performance. API keys can be generated and rotated under Settings > Developer > API Keys.
