# Architecture Notes

Keep provider routing, authentication, request validation, retries, and response normalization as separate concerns. Provider-specific behavior should not leak into the public contract.
