# Update the index

## Generate the new index

Use https://github.com/schuemie/PubMedToSqlite to generate or update the PubMed.sqlite file, then

```sh
uv run jane-index --sqlite e:/Medline/PubMed.sqlite --out ./index
```

## Tar

```sh
tar -C index -cf jane-index.tar .
```

## Push to server

```sh
"put jane-index.tar" | sftp -C -i "$HOME\.ssh\jane_key" -b - jane@sftp.ohdsi.org
```

## Trigger index swap

```sh
curl.exe -sS --fail-with-body --max-time 1800 -X POST -H "@$HOME\.jane-header" https://jane.biosemantics.org/_jane_deploy/index
```

# Update the code

```sh
curl -sS --fail-with-body --max-time 1500 -X POST -H @"$HOME/.jane-header" https://jane.biosemantics.org/_jane_deploy/code-now
```