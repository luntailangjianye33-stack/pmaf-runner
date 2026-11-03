"""Conservative accounting estimates, distinct from provider invoice totals.

Rates checked 2026-10-31. FX allowances (USD=220 JPY, CNY=33 JPY) include
currency/tax headroom, not a quoted exchange rate. No free-credit assumptions.
Unknown usage retains the full reservation. The runtime halts on an overrun.
"""
from decimal import Decimal, ROUND_CEILING
from .accounts import digest,json_bytes
from .configuration import loads
from .native_search import SEARCH_ENDPOINTS
from .providers.protocol import parse_reply
from .providers.http import HttpResult
from .store import immutable

# JPY per million tokens; deliberately use the highest cache input tier for
# Anthropic and conservatively round the international Qwen rate upward.
RATES={
 ('OpenAI','gpt-6.1-sol'):(440,2200),
 ('OpenAI','gpt-6-luna'):(22,110),
 ('Anthropic','claude-sonnet-5-5'):(880,2200),
 ('Google','gemini-3.8-flash'):(165,825),
 ('DeepSeek','deepseek-flash'):(66,264),
 ('Alibaba Cloud','qwen3.5-397b-a17b'):(146,872),
}
SEARCH_FEE={'OpenAI':2.2,'Anthropic':2.2,'Google':3.08,
            'DeepSeek':0.165,'Alibaba Cloud':2.43}
SOURCES=[
 'https://developers.openai.com/api/docs/pricing',
 'https://platform.claude.com/docs/en/about-claude/pricing',
 'https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool',
 'https://ai.google.dev/gemini-api/docs/pricing',
 'https://api-docs.deepseek.com/quick_start/pricing/',
 'https://help.aliyun.com/en/model-studio/model-pricing',
 'https://help.aliyun.com/en/model-studio/web-search',
]


def is_search(wire):
    return bool(wire.body.get('tools')) or wire.url in SEARCH_ENDPOINTS.values()


def cost(wire,input_tokens,output_tokens,search_calls=0):
    for n in (input_tokens,output_tokens,search_calls):
        if type(n) is not int or n<0: raise ValueError('Missing billable usage')
    a,b=RATES[(wire.provider,wire.model)]
    # JPY / million tokens * micro-JPY / JPY = micro-JPY / token.
    return int((Decimal(a)*input_tokens+Decimal(b)*output_tokens+
        Decimal(str(SEARCH_FEE[wire.provider]))*search_calls*1000000).to_integral_value(rounding=ROUND_CEILING))


class PricedBudget:
    def __init__(self,budget): self.budget=budget; self.requests={}

    @staticmethod
    def reservation_terms(wire):
        """Return the same accounting envelope used by the live guard without sending."""
        native=is_search(wire)
        inputs=2_000_000 if native else len(json_bytes(wire.body))+4096
        output=wire.body.get('max_output_tokens',wire.body.get('max_tokens',
            wire.body.get('generationConfig',{}).get('maxOutputTokens',
            wire.body.get('parameters',{}).get('max_tokens',2048))))
        if wire.provider=='Alibaba Cloud':
            output+=wire.body.get('thinking_budget',wire.body.get('parameters',{}).get('thinking_budget',0))
        if wire.provider=='DeepSeek' and native: inputs=output=0
        bound=cost(wire,inputs,output,10 if native else 0)
        return bound, inputs, output, native

    def reserve(self,call_id,wire):
        bound,inputs,output,native=self.reservation_terms(wire)
        self.budget.reserve(call_id,bound,digest(json_bytes(wire.body)))
        self.requests[call_id]=wire
        immutable(self.budget._path(call_id)/'pricing.json',json_bytes({
            'provider':wire.provider,'model':wire.model,'native_search':native,
            'input_allowance':inputs,'output_limit':output,
            'bound_micros':bound,'basis':'conservative_accounting_estimate',
            'rates_jpy_per_million':RATES[(wire.provider,wire.model)],'sources':SOURCES}))

    def settle(self,call_id,reply):
        wire=self.requests[call_id]; usage=reply.usage; amount=None
        try:
            native=is_search(wire)
            if not native:
                amount=cost(wire,usage['input_tokens'],usage['output_tokens'])
            elif wire.provider=='DeepSeek':
                data=loads(reply.raw)
                if not isinstance(data.get('results'),list): raise ValueError('Search failed')
                amount=cost(wire,0,0,1)
            elif wire.provider=='Alibaba Cloud':
                # Treat intent count as an accounting estimate, never invoice
                # evidence. Ten retrieval fees are retained even for one intent.
                packets=[loads(line[5:].strip()) for line in reply.raw.decode().splitlines()
                    if line.startswith('data:') and line[5:].strip() not in ('','[DONE]')]
                u=packets[-1]['usage']
                count=u['plugins']['search']['count']
                amount=cost(wire,u['input_tokens'],u['output_tokens'],max(10,count))
            else:
                parsed=parse_reply(wire,HttpResult(200,reply.raw,None))
                data=loads(reply.raw)
                if wire.provider=='OpenAI':
                    calls=sum(x.get('type')=='web_search_call' for x in data['output'])
                elif wire.provider=='Anthropic':
                    calls=data['usage']['server_tool_use']['web_search_requests']
                else: calls=1  # Google 3+ bills grounded requests, not queries.
                amount=cost(wire,parsed.usage['input_tokens'],parsed.usage['output_tokens'],calls)
        except (ValueError,TypeError,KeyError,IndexError):
            amount=None
        self.budget.settle(call_id,amount,dict(usage,accounting='conservative_estimate_not_invoice'))
