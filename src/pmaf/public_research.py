"""Direct public HTTPS acquisition and Bing RSS search; no search API credential.

All outputs require ResearchAudit review before forecasting-model exposure.
Public search RSS availability is checked at deployment; failures remain failures.
"""
import http.client
import ipaddress
import socket
import ssl
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urljoin, urlencode
from .accounts import json_bytes
from .research_audit import check_url


def public_addresses(host):
    addresses=list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)))
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError('Source DNS includes a non-public address')
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host,timeout=timeout,context=ssl.create_default_context())
        self.address=address

    def connect(self):
        raw=socket.create_connection((self.address,443),self.timeout)
        try:
            self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def fetch_public(url, *, timeout=30, max_bytes=5*1024*1024, redirects=3):
    if not 0 < timeout <= 120 or not 1 <= max_bytes <= 20*1024*1024:
        raise ValueError('Invalid acquisition bounds')
    deadline=time.monotonic()+timeout
    visited=[]
    for _ in range(redirects+1):
        check_url(url)
        parts=urlsplit(url)
        host=parts.hostname.encode('idna').decode('ascii')
        addresses=public_addresses(host)
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError('Acquisition deadline elapsed')
        conn=PinnedHTTPS(host,addresses[0],remaining)
        visited.append(url)
        try:
            path=parts.path or '/'
            if parts.query: path+='?'+parts.query
            conn.request('GET',path,headers={'User-Agent':'PMAF-Research/1.1',
                         'Accept-Encoding':'identity','Accept':'*/*'})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if not location: raise ValueError('Missing redirect location')
                url=urljoin(url,location)
                continue
            if response.status!=200: raise ValueError('Source HTTP status '+str(response.status))
            if response.getheader('Content-Encoding','identity')!='identity':
                raise ValueError('Compressed source response requires a bounded extractor')
            chunks=[]; size=0
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0: raise TimeoutError('Acquisition deadline elapsed')
                if conn.sock: conn.sock.settimeout(remaining)
                block=response.read1(min(65536,max_bytes-size+1))
                if not block: break
                chunks.append(block);size+=len(block)
                if size>max_bytes: raise ValueError('Source exceeds byte limit')
            if type(response.length) is int and response.length>0:
                raise ValueError('Truncated source')
            return b''.join(chunks),response.getheader('Content-Type','application/octet-stream'),visited
        finally:
            conn.close()
    raise ValueError('Too many source redirects')


def parse_search(raw, *, max_results=5):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('XML declarations are not allowed')
    root=ET.fromstring(raw)
    if root.tag!='rss': raise ValueError('Search response is not RSS')
    results=[]
    for item in root.findall('./channel/item'):
        url=item.findtext('link','').strip()
        try: check_url(url)
        except ValueError: continue
        results.append({'url':url,'title':item.findtext('title',''),
                        'snippet':item.findtext('description','')})
        if len(results)>=max_results: break
    return results


def direct_search(query, *, fetch=fetch_public):
    if not isinstance(query,str) or not 1<=len(query)<=500:
        raise ValueError('Invalid search query')
    # Output remains quarantined, including snippets; domain filtering is not review.
    url='https://www.bing.com/search?'+urlencode({'format':'rss','q':query})
    raw,content_type,route=fetch(url,max_bytes=1024*1024)
    results=parse_search(raw)
    return json_bytes({'backend':'bing-rss','query':query,'results':results,
                       'source_response':raw.decode('utf-8')}),'application/json',route+[r['url'] for r in results]
