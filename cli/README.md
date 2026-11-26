# CLI

WP02 extracts an environment document to a new file. It uses a server key from
`FLAGSMITH_SERVER_KEY` for HTTP, or the installed Flagsmith v2 CLI's configured
project and credentials. The document can contain environment keys and
identity overrides. Keep the output in a private location.

```powershell
python -m cli.extract --output .data/environment.json http http://127.0.0.1:18000
python -m cli.extract --output .data/environment-cli.json flagsmith --environment Demo
```

The in-process gate can call `compiler.extractor.extract_in_transaction`
with the environment's database ID inside its Django atomic block. The SDK
mapper reads the proposed state through that connection.
