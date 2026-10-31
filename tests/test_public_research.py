import unittest
from unittest.mock import patch
from pmaf.public_research import public_addresses, fetch_public, parse_search


class PublicResearchTests(unittest.TestCase):
    def test_dns_private_address_blocks_connection(self):
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError): public_addresses('example.org')

    def test_mixed_dns_is_blocked(self):
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443)),
                                                     (2,1,6,'',('169.254.169.254',443))]):
            with self.assertRaises(ValueError): public_addresses('example.org')

    def test_forbidden_url_is_blocked_before_dns(self):
        with patch('socket.getaddrinfo') as resolver:
            with self.assertRaises(ValueError): fetch_public('https://polymarket.com/')
            resolver.assert_not_called()

    def test_search_omits_known_prohibited_domain(self):
        raw=b'<rss><channel><item><link>https://kalshi.com/</link></item><item><link>https://ec.europa.eu/</link><title>GDP</title></item></channel></rss>'
        self.assertEqual([r['url'] for r in parse_search(raw)],['https://ec.europa.eu/'])

    def test_html_and_entity_search_responses_rejected(self):
        for raw in (b'<html/>',b'<!DOCTYPE rss><rss/>'):
            with self.assertRaises(ValueError): parse_search(raw)


if __name__=='__main__': unittest.main()
