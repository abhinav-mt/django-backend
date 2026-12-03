## Admin Incident Polling Contract

- **Query param**: `GET /api/incidents/admin/?updated_after=<ISO 8601>` returns incidents with `updated_at` greater than `updated_after` minus 10 seconds (omit the param for the full list).
- **Response header**: `X-Server-Time` contains the current UTC ISO 8601 timestamp captured before the query runs; pass this value as `updated_after` on the next poll.
- **10-second overlap**: The server subtracts 10 seconds from `updated_after` to catch updates that commit slightly after `updated_at` is stamped.
- **Client merge**: Clients must merge returned incidents into their local state by `id` because the 10-second overlap can return harmless duplicates.
