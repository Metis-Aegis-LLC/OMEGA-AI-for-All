# Local library endpoint

OMEGA can search a local library (for example a curated archive on another node) before anything
else. Set `search.alexandria_url` in `config.yaml`. The library needs one endpoint:

```
GET {alexandria_url}/search?q=<question>&k=8
```

returning

```json
{"results": [{"title": "…", "url": "…", "detail": "who, where, year", "text": "the passage, 120-1500 characters"}]}
```

Library passages get the top trust tier ("Your library (curated)"), are always eligible for an answer
even with few keyword matches, and are cited like any other source.
