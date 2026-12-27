"""Only the openSUSE directory index takes a jsontable query parameter."""
from pathlib import Path
import sys


def patch(path):
    source = path.read_text()
    marker = 'indexURL := *u'
    if marker in source:
        return
    start = source.index('func (s *opensuse) getTarballName(')
    end = source.index('// Parse JSON response.', start)
    lookup = source[start:end]
    if lookup.count('u.RawQuery = query.Encode()') != 1 or 'http.Get(u.String())' not in lookup:
        raise ValueError('unexpected openSUSE directory parser')
    lookup = lookup.replace('query := u.Query()', '''indexURL := *u
	indexURL.Path = strings.TrimSuffix(indexURL.Path, "/") + "/"
	query := indexURL.Query()''').replace('u.RawQuery', 'indexURL.RawQuery')
    lookup = lookup.replace('u.String()', 'indexURL.String()').replace('http.Get(', 's.client.Get(')
    source = source[:start] + lookup + source[end:]
    source = source.replace('if resp.StatusCode == http.StatusNotFound {',
                            'defer resp.Body.Close()\n\tif resp.StatusCode < 200 || resp.StatusCode >= 300 {')
    path.write_text(source)


if __name__ == '__main__':
    patch(Path(sys.argv[1]))
