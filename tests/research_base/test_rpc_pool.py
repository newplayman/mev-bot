import json
import io
import tempfile
import unittest
from urllib.error import HTTPError
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

from research.base.rpc_pool import Endpoint, LogDisputeError, RpcCallError, RpcPool, read_env_file


class RetainedTempDir:
    """External temporary fixture directory retained after each test (no cleanup)."""
    def __enter__(self):
        return tempfile.mkdtemp(prefix="base-rpc-test-")
    def __exit__(self, *_):
        return False


class RpcPoolTests(unittest.TestCase):
    def test_env_parser_does_not_expand_shell_and_skips_empty_values(self):
        with RetainedTempDir() as tmp:
            p = Path(tmp) / "rpc.env"
            p.write_text('RPC_BASE_ALCHEMY_HTTP="https://x/key"\nRPC_OP_ALCHEMY_HTTP=\nexport BAD=thing\n')
            parsed = read_env_file(p)
            self.assertEqual(parsed, {"RPC_BASE_ALCHEMY_HTTP": "https://x/key"})

    def test_read_allowlist_and_method_counts_and_ledger(self):
        responses = []
        def fake(url, req, timeout):
            responses.append(req["method"])
            return {"result": "0x123"}
        with RetainedTempDir() as tmp:
            ledger = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "https://redacted", rps=100)],
                           transport=fake, ledger_path=ledger, sleep=lambda _: None)
            self.assertEqual(pool.call("base", "eth_blockNumber"), "0x123")
            self.assertEqual(pool.endpoints[0].calls["eth_blockNumber"], 1)
            data = json.loads(ledger.read_text())
            self.assertEqual(data[0]["provider"], "mock")
            self.assertEqual(data[0]["estimated_cu"], 10)
            with self.assertRaises(ValueError):
                pool.call("base", "eth_sendRawTransaction", ["sensitive"])
            self.assertEqual(len(responses), 1)
            pool.close()

    def test_errors_are_redacted_and_trigger_backoff(self):
        def bad(url, req, timeout):
            raise RuntimeError("https://secret/key leaked")
        ep = Endpoint("mock", "base", "https://secret/key", rps=100)
        pool = RpcPool([ep], transport=bad, sleep=lambda _: None)
        with self.assertRaises(RpcCallError) as ctx:
            pool.call("base", "eth_chainId", retries=0)
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(ep.failures, 1)
        self.assertGreater(ep.cooldown_until, 0)
        with RetainedTempDir() as tmp:
            path = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "https://redacted")],
                           transport=lambda *_: (_ for _ in ()).throw(RuntimeError("offline")),
                           ledger_path=path, sleep=lambda _: None)
            with self.assertRaises(RpcCallError):
                pool.call("base", "eth_blockNumber", retries=0)
            self.assertEqual(json.loads(path.read_text())[0]["calls"], 1)
            pool.close()
            restarted = RpcPool([Endpoint("mock", "base", "https://redacted")],
                                transport=lambda *_: {"result": "ok"}, ledger_path=path,
                                sleep=lambda _: None)
            self.assertEqual(restarted._group_usage(restarted.endpoints[0])["day_cu"], 10)
            restarted.call("base", "eth_blockNumber")
            self.assertEqual(json.loads(path.read_text())[0]["calls"], 2)
            self.assertEqual(json.loads(path.read_text())[0]["calls_by_method"]["eth_blockNumber"], 2)
            self.assertEqual(json.loads(path.read_text())[0]["estimated_cu"], 20)
            restarted.close()

    def test_quota_threshold_slows_but_does_not_stop_and_shares_budget_group(self):
        calls = []
        eps = [Endpoint("base", "base", "https://hidden", monthly_cu_limit=20,
                        budget_group="account"),
               Endpoint("op", "optimism", "https://hidden", monthly_cu_limit=20,
                        budget_group="account")]
        pool = RpcPool(eps, transport=lambda _u, req, _t: calls.append(req["method"]) or {"result": "ok"},
                       sleep=lambda _: None)
        pool.call("base", "eth_blockNumber")
        pool.call("base", "eth_blockNumber")
        self.assertEqual(pool._group_usage(eps[1])["month_cu"], 20)
        pool.call("optimism", "eth_blockNumber")
        self.assertEqual(len(calls), 3)
        self.assertLessEqual(eps[1].rps, 0.1)
        pool.close()

    def test_same_ledger_allows_parallel_pool_instances_and_appends_attempts(self):
        with RetainedTempDir() as tmp:
            path = Path(tmp) / "usage.json"
            first = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path)
            second = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path)
            first._ledger_event(first.endpoints[0], "eth_blockNumber", "begin")
            second._ledger_event(second.endpoints[0], "eth_blockNumber", "success")
            events = [json.loads(x) for x in path.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual(len(events), 2)
            self.assertEqual(len({x["request_id"] for x in events}), 2)
            first.close()
            second.close()

    def test_jsonl_event_path_is_rejected_without_overwriting_existing_file(self):
        with RetainedTempDir() as tmp:
            event_path=Path(tmp)/"events.jsonl"
            sentinel=b"retained-event-evidence\n"
            event_path.write_bytes(sentinel)
            with self.assertRaisesRegex(ValueError,"must name the JSON snapshot"):
                RpcPool([Endpoint("mock","base","url")],ledger_path=event_path)
            self.assertEqual(event_path.read_bytes(),sentinel)

    def test_uniswapx_orders_uses_fixed_official_get_and_shared_meta_ledger(self):
        from urllib.request import Request
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return b'{"orders":[]}'
        captured=[]
        def fake_open(request, timeout):
            captured.append((request, timeout))
            return Response()
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            with patch("urllib.request.urlopen",side_effect=fake_open):
                result=pool.get_uniswapx_orders(return_meta=True)
            request=result
            self.assertEqual(request["body"],{"orders":[]})
            self.assertEqual(request["provider"],"uniswapx_base_orders")
            self.assertTrue(request["request_id"] and request["attempt_id"])
            self.assertEqual(len(captured),1)
            req=captured[0][0]
            self.assertIsInstance(req,Request)
            self.assertEqual(req.full_url,"https://api.uniswap.org/v2/orders?orderStatus=open&chainId=8453&orderType=Dutch_V3&limit=50")
            self.assertEqual(req.get_header("User-agent"),"Mozilla/5.0 base-research/0.1")
            events=[json.loads(line) for line in ledger.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual([event["outcome"] for event in events],["begin","success"])
            self.assertEqual(events[0]["request_id"],request["request_id"])
            self.assertEqual(events[0]["attempt_id"],request["attempt_id"])
            with self.assertRaises(TypeError):
                pool.get_uniswapx_orders(url="https://example.invalid")

    def test_uniswapx_terminal_lookup_is_fixed_hash_only_and_rate_limited(self):
        from urllib.request import Request
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return b'{"orders":[]}'
        captured=[]
        def fake_open(request, timeout):
            captured.append((request,timeout))
            return Response()
        order_hash="0x"+"ab"*32
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            with self.assertRaisesRegex(ValueError,"invalid UniswapX order hash"):
                pool.get_uniswapx_order_terminal("not-a-hash")
            self.assertEqual(captured,[])
            with patch("urllib.request.urlopen",side_effect=fake_open):
                meta=pool.get_uniswapx_order_terminal(order_hash,return_meta=True)
            self.assertEqual(meta["body"],{"orders":[]})
            self.assertEqual(meta["provider"],"uniswapx_base_terminal")
            self.assertTrue(meta["request_id"] and meta["attempt_id"])
            self.assertEqual(len(captured),1)
            req=captured[0][0]
            self.assertIsInstance(req,Request)
            self.assertEqual(req.full_url,"https://api.uniswap.org/v2/orders?orderHash="+order_hash+
                             "&orderStatus=filled&chainId=8453&limit=1")
            self.assertEqual(req.get_header("User-agent"),"Mozilla/5.0 base-research/0.1")
            ep=next(e for e in pool.endpoints if e.alias=="uniswapx_base_terminal")
            self.assertLessEqual(ep.rps,0.1)
            events=[json.loads(line) for line in ledger.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual([e["outcome"] for e in events],["begin","success"])
            self.assertEqual(events[0]["request_id"],meta["request_id"])
            self.assertEqual(events[0]["attempt_id"],meta["attempt_id"])

    def test_morpho_graphql_query_is_fixed_post_read_only_and_ledgered(self):
        from urllib.request import Request
        body=b'{"data":{"__typename":"Query"}}'
        captured=[]
        class Response(io.BytesIO):
            status=200
            headers={"Content-Type":"application/json"}
            def __enter__(self): return self
            def __exit__(self,*_): self.close()
        def fake_open(req,timeout):
            captured.append((req,timeout)); return Response(body)
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            with self.assertRaisesRegex(ValueError,"only GraphQL query"):
                pool.query_morpho_graphql("mutation { nope }")
            self.assertEqual(captured,[])
            with patch("urllib.request.urlopen",side_effect=fake_open):
                meta=pool.query_morpho_graphql("query { __typename }",return_meta=True)
            req=captured[0][0]
            self.assertIsInstance(req,Request)
            self.assertEqual(req.full_url,"https://api.morpho.org/graphql")
            self.assertEqual(req.get_method(),"POST")
            self.assertEqual(req.get_header("User-agent"),"Mozilla/5.0 base-research/0.1")
            self.assertEqual(meta["body"],{"data":{"__typename":"Query"}})
            self.assertEqual(meta["raw_sha256"],__import__("hashlib").sha256(body).hexdigest())
            events=[json.loads(line) for line in ledger.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual([e["outcome"] for e in events],["begin","success"])
            self.assertEqual(events[0]["request_id"],meta["request_id"])
            self.assertEqual(events[0]["attempt_id"],meta["attempt_id"])
            pool.close()

    def test_morpho_graphql_errors_are_ledgered_without_raw_message(self):
        body=b'{"errors":[{"message":"diagnostic text with sensitive context"}]}'
        null_body=b'{"data":null}'
        class Response(io.BytesIO):
            def __init__(self,content): super().__init__(content); self.status=200; self.headers={}
            def __enter__(self): return self
            def __exit__(self,*_): self.close()
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            with patch("urllib.request.urlopen",return_value=Response(body)):
                with self.assertRaisesRegex(RpcCallError,"query returned errors"):
                    pool.query_morpho_graphql("query { __typename }")
            with patch("urllib.request.urlopen",return_value=Response(null_body)):
                with self.assertRaisesRegex(RpcCallError,"returned null data") as ctx:
                    pool.query_morpho_graphql("query { __typename }")
            self.assertEqual(ctx.exception.details["error_type"],"graphql_data_null")
            self.assertEqual(ctx.exception.details["raw_text"],null_body.decode())
            rows=[json.loads(line) for line in ledger.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual([e["outcome"] for e in rows],["begin","error","begin","error"])
            self.assertEqual(rows[1]["reason"],"graphql_errors")
            self.assertEqual(rows[3]["reason"],"graphql_data_null")
            self.assertNotIn("diagnostic text",ledger.with_suffix(".jsonl").read_text())
            pool.close()

    def test_blockscout_pro_key_auth_cursor_paging_and_metadata_are_safe(self):
        from email.message import Message
        from urllib.request import Request
        secret="proapi_mockcredentialvalue"
        body={"items":[{"index":1}],"next_page_params":{"block_number":123,"index":7,
              "items_count":50,"apikey":secret}}
        class Response:
            def __init__(self):
                self.headers=Message(); self.headers["x-credits-remaining"]="90000"; self.headers["x-credits-used"]="20"
            def __enter__(self): return self
            def __exit__(self,*_): return False
            def read(self): return json.dumps(body).encode()
        captured=[]
        with RetainedTempDir() as tmp:
            root=Path(tmp); env=root/"rpc.env"; env.write_text(f"BLOCKSCOUT_PRO_API_KEY={secret}\n")
            ledger=root/"usage.json"
            self.assertTrue(read_env_file(env).get("BLOCKSCOUT_PRO_API_KEY"))
            pool=RpcPool.from_env(env_path=env,ledger_path=ledger)
            pool.sleep=lambda _:None
            with patch("urllib.request.urlopen",side_effect=lambda req,timeout:captured.append(req) or Response()):
                first=pool.get_blockscout_logs("base","0x"+"11"*20,{},api="v2",return_meta=True)
                second=pool.get_blockscout_logs("base","0x"+"11"*20,first["body"]["next_page_params"],api="v2",return_meta=True)
            self.assertEqual(first["body"]["next_page_params"],{"block_number":123,"index":7,"items_count":50})
            self.assertEqual(first["credits_remaining"],90000)
            self.assertTrue(first["request_id"] and first["attempt_id"])
            self.assertEqual(second["provider"],"blockscout_pro")
            self.assertEqual(len(captured),2)
            req=captured[0]
            self.assertIsInstance(req,Request)
            self.assertTrue(req.full_url.startswith("https://api.blockscout.com/8453/api/v2/addresses/"))
            self.assertTrue(req.get_header("Authorization").startswith("Bearer proapi_"))
            self.assertFalse(secret in req.full_url)
            page_req=captured[1].full_url
            self.assertIn("block_number=123",page_req); self.assertIn("index=7",page_req); self.assertIn("items_count=50",page_req)
            self.assertFalse("apikey" in page_req.lower())
            event_text=ledger.with_suffix(".jsonl").read_text()
            self.assertFalse(secret in event_text)
            self.assertFalse("apikey" in event_text.lower())
            pool.close()

    def test_blockscout_pro_credit_remaining_at_80_percent_slows_shared_rate(self):
        from email.message import Message
        class Response:
            def __enter__(self): return self
            def __exit__(self,*_): return False
            def read(self): return b'{"items":[],"next_page_params":null}'
            @property
            def headers(self):
                h=Message(); h["x-credits-remaining"]="20000"; return h
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            pool._blockscout_pro_api_key="proapi_mockcredentialvalue"
            with patch("urllib.request.urlopen",return_value=Response()):
                meta=pool.get_blockscout_pro_address_logs("optimism","0x"+"22"*20,return_meta=True)
                self.assertEqual(meta["credits_remaining"],20000)
                self.assertEqual(meta["credit_state"],"measured")
                pool.get_blockscout_pro_address_logs("optimism","0x"+"22"*20)
            ep=next(e for e in pool.endpoints if e.alias=="blockscout_pro")
            self.assertLessEqual(ep.rps,0.1)
            state=json.loads(ledger.with_name("provider_rate_state.json").read_text())
            self.assertEqual(state["credits:blockscout_pro"]["remaining"],20000)
            self.assertEqual(state["credits:blockscout_pro"]["state"],"measured")
            pool.close()

    def test_blockscout_pro_transaction_resources_are_fixed_and_ledgered(self):
        from email.message import Message
        from urllib.request import Request
        calls=[]
        class Response:
            def __init__(self, body): self.body=body
            def __enter__(self): return self
            def __exit__(self,*_): return False
            def read(self): return json.dumps(self.body).encode()
            @property
            def headers(self):
                h=Message(); h["x-credits-remaining"]="99000"; return h
        def fake_open(req, timeout):
            calls.append(req)
            return Response({"hash":"0x"+"ab"*32,"items":[],"next_page_params":None})
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            secret="proapi_mockcredentialvalue"
            pool._blockscout_pro_api_key=secret
            tx_hash="0x"+"ab"*32
            with patch("urllib.request.urlopen",side_effect=fake_open):
                detail=pool.get_blockscout_pro_transaction("optimism",tx_hash,resource="transaction")
                logs=pool.get_blockscout_pro_transaction("optimism",tx_hash,resource="logs")
                internal=pool.get_blockscout_pro_transaction("optimism",tx_hash,resource="internal-transactions",
                    page={"block_number":123,"index":7,"items_count":50,"transaction_index":2})
            self.assertEqual(detail["body"]["hash"],tx_hash)
            self.assertEqual(logs["body"]["next_page_params"],None)
            self.assertEqual(internal["body"]["next_page_params"],None)
            self.assertEqual([r.full_url for r in calls],[
                f"https://api.blockscout.com/10/api/v2/transactions/{tx_hash}",
                f"https://api.blockscout.com/10/api/v2/transactions/{tx_hash}/logs",
                f"https://api.blockscout.com/10/api/v2/transactions/{tx_hash}/internal-transactions?block_number=123&index=7&items_count=50&transaction_index=2"])
            self.assertTrue(all(r.get_header("Authorization")=="Bearer "+secret for r in calls))
            self.assertTrue(all(secret not in r.full_url for r in calls))
            self.assertTrue(all(r.get_header("User-agent")=="Mozilla/5.0 base-research/0.1" for r in calls))
            self.assertTrue(all(x["provider"]=="blockscout_pro" and x["request_id"] and x["attempt_id"] for x in (detail,logs,internal)))
            events=[json.loads(s) for s in ledger.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual([(e["method"],e["outcome"]) for e in events], [
                ("blockscout_pro_tx_transaction","begin"),("blockscout_pro_tx_transaction","success"),
                ("blockscout_pro_tx_logs","begin"),("blockscout_pro_tx_logs","success"),
                ("blockscout_pro_tx_internal_transactions","begin"),("blockscout_pro_tx_internal_transactions","success")])
            self.assertNotIn(secret,ledger.with_suffix(".jsonl").read_text())
            pool.close()

    def test_blockscout_pro_transaction_rejects_unlisted_inputs(self):
        with RetainedTempDir() as tmp:
            pool=RpcPool([],ledger_path=Path(tmp)/"usage.json",sleep=lambda _:None)
            pool._blockscout_pro_api_key="proapi_mockcredentialvalue"
            with self.assertRaises(ValueError):
                pool.get_blockscout_pro_transaction("optimism","0x123",resource="transaction")
            with self.assertRaises(ValueError):
                pool.get_blockscout_pro_transaction("optimism","0x"+"ab"*32,resource="raw-trace")
            with self.assertRaises(ValueError):
                pool.get_blockscout_pro_transaction("optimism","0x"+"ab"*32,resource="internal-transactions",page={"apikey":"not-allowed"})
            self.assertEqual(pool.endpoints,[])
            pool.close()

    def test_public_endpoint_is_preferred_and_capability_routes_by_log_span(self):
        seen=[]
        public=Endpoint("base_public","base","public",monthly_cu_limit=None,max_log_span=10,capabilities={"eth_getLogs"})
        alchemy=Endpoint("alchemy_base","base","alchemy",max_log_span=10,capabilities={"eth_getLogs"})
        pool=RpcPool([alchemy,public],transport=lambda url,req,_t: seen.append((url,req["method"])) or {"result":[]},sleep=lambda _:None)
        pool.call("base","eth_getLogs",[{"fromBlock":"0x1","toBlock":"0xa"}],retries=0)
        self.assertEqual(seen[-1][0],"public")
        pool.close()

    def test_log_fingerprint_covers_sorted_content(self):
        a={"blockHash":"0xAA","transactionHash":"0xBB","logIndex":"0x1","data":"0x00","topics":["0xCC"]}
        b={"blockHash":"0xaa","transactionHash":"0xbb","logIndex":"0x1","data":"0x00","topics":["0xcc"]}
        self.assertEqual(RpcPool.log_fingerprint([a]),RpcPool.log_fingerprint([b]))

    def test_public_pool_exhaustion_uses_alchemy_once_with_reason(self):
        seen=[]
        def fake(url,req,_timeout):
            seen.append(url)
            if url.startswith("pub"): raise RuntimeError("down")
            return {"result":"0x10"}
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"shared.json"
            pool=RpcPool([Endpoint("pub_a","base","pub-a",monthly_cu_limit=None),
                          Endpoint("pub_b","base","pub-b",monthly_cu_limit=None),
                          Endpoint("alchemy_base","base","alchemy",monthly_cu_limit=1000)],
                         transport=fake,ledger_path=ledger,sleep=lambda _:None)
            self.assertEqual(pool.call("base","eth_blockNumber"),"0x10")
            self.assertEqual(seen.count("alchemy"),1)
            events=[json.loads(x) for x in ledger.with_suffix(".jsonl").read_text().splitlines()]
            begin=[x for x in events if x["outcome"]=="begin" and x["provider"]=="alchemy_base"]
            self.assertEqual(len(begin),1)
            self.assertEqual(begin[0]["reason"],"all_public_failed")
            pool.close()

    def test_unmeasured_ordinary_read_tries_public_before_alchemy(self):
        seen=[]
        public=Endpoint("pub","base","public",capabilities={"eth_chainId"},monthly_cu_limit=None)
        alchemy=Endpoint("alchemy_base","base","alchemy",capabilities={"eth_getBlockByNumber"})
        pool=RpcPool([alchemy,public],transport=lambda url,req,_t:seen.append((url,req["method"])) or {"result":"0xblock"},sleep=lambda _:None)
        value=pool.call("base","eth_getBlockByNumber",["latest",False],retries=0)
        self.assertEqual(value,"0xblock")
        self.assertEqual(seen,[("public","eth_getBlockByNumber")])
        pool.close()

    def test_unmeasured_ordinary_read_uses_alchemy_only_after_public_failure(self):
        seen=[]
        def fake(url,req,_timeout):
            seen.append((url,req["method"]))
            if url=="public": raise RuntimeError("offline")
            return {"result":"0xblock"}
        public=Endpoint("pub","base","public",capabilities={"eth_chainId"},monthly_cu_limit=None)
        alchemy=Endpoint("alchemy_base","base","alchemy",capabilities={"eth_getBlockByNumber"})
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            pool=RpcPool([alchemy,public],transport=fake,ledger_path=ledger,sleep=lambda _:None)
            self.assertEqual(pool.call("base","eth_getBlockByNumber",["latest",False]),"0xblock")
            self.assertEqual([u for u,_ in seen], ["public","alchemy"])
            events=[json.loads(x) for x in ledger.with_suffix(".jsonl").read_text().splitlines()]
            alchemy_begin=next(x for x in events if x["outcome"]=="begin" and x["provider"]=="alchemy_base")
            self.assertEqual(alchemy_begin["reason"],"all_public_failed")
            pool.close()

    def test_public_log_span_unsupported_routes_to_archive_fallback_with_reason(self):
        seen=[]
        public=Endpoint("pub","base","pub",monthly_cu_limit=None,max_log_span=1,capabilities={"eth_getLogs"})
        fallback=Endpoint("alchemy_base","base","alchemy",max_log_span=100,archive=True,
                          capabilities=set({"eth_getLogs"}))
        with RetainedTempDir() as tmp:
            path=Path(tmp)/"ledger.json"
            pool=RpcPool([public,fallback],transport=lambda url,req,_t:seen.append(url) or {"result":[]},
                         ledger_path=path,sleep=lambda _:None)
            pool.call("base","eth_getLogs",[{"fromBlock":"0x1","toBlock":"0xa"}],retries=0)
            self.assertEqual(seen,["alchemy"])
            begin=[json.loads(x) for x in path.with_suffix(".jsonl").read_text().splitlines() if json.loads(x)["outcome"]=="begin"]
            alch=next(x for x in begin if x["provider"]=="alchemy_base")
            self.assertEqual(alch["reason"],"public_log_span_unverified")
            pool.close()

    def test_circuit_breaker_recovers_after_cooldown(self):
        ep=Endpoint("mock","base","url",cooldown_until=0)
        pool=RpcPool([ep],transport=lambda *_:{"result":"ok"},sleep=lambda _:None)
        ep.failures=2; ep.cooldown_until=0
        self.assertEqual(pool.call("base","eth_blockNumber",retries=0),"ok")
        self.assertEqual(ep.failures,0)
        pool.close()

    def test_cross_provider_log_disagreement_is_reported_without_union(self):
        def fake(url,req,_timeout):
            log={"blockHash":"0x1","transactionHash":"0x2","logIndex":"0x0","data":"0x00","topics":[]}
            return {"result":[log] if url=="one" else []}
        pool=RpcPool([Endpoint("one","base","one",monthly_cu_limit=None,capabilities={"eth_getLogs"}),
                      Endpoint("two","base","two",monthly_cu_limit=None,capabilities={"eth_getLogs"})],
                     transport=fake,sleep=lambda _:None)
        outcome=pool.compare_logs("base",[{"fromBlock":"0x1","toBlock":"0x1"}],sample_rate=1.0)
        self.assertEqual(outcome["status"],"dispute")
        self.assertEqual(outcome["counts"],[1,0])
        pool.close()

    def test_call_raises_dispute_with_raw_source_metadata(self):
        from unittest.mock import patch
        def fake(url,req,_timeout):
            log={"blockHash":"0x1","transactionHash":"0x2","logIndex":"0x0","data":"0x00","topics":[]}
            return {"result":[log] if url=="one" else []}
        pool=RpcPool([Endpoint("one","base","one",monthly_cu_limit=None,max_log_span=1,capabilities={"eth_getLogs"}),
                      Endpoint("two","base","two",monthly_cu_limit=None,max_log_span=1,capabilities={"eth_getLogs"})],
                     transport=fake,sleep=lambda _:None)
        with patch("random.random",return_value=0.0):
            with self.assertRaises(LogDisputeError) as ctx:
                pool.call("base","eth_getLogs",[{"fromBlock":"0x1","toBlock":"0x1"}],retries=0)
        self.assertEqual(ctx.exception.details["status"],"dispute")
        self.assertEqual(len(ctx.exception.details["result"]),1)
        self.assertEqual(ctx.exception.details["provider"],"one")
        pool.close()

    def test_chain_id_return_meta_uses_verification_attempt_ids(self):
        ep=Endpoint("base_public","base","public",expected_chain_id=8453)
        pool=RpcPool([ep],transport=lambda _u,req,_t:{"result":"0x2105"},sleep=lambda _:None)
        result=pool.call_with_meta("base","eth_chainId")
        self.assertEqual(result["result"],"0x2105")
        self.assertEqual(result["provider"],"base_public")
        self.assertTrue(result["request_id"] and result["attempt_id"])
        pool.close()

    def test_historical_route_respects_measured_depth_ceiling(self):
        seen=[]
        ep=Endpoint("archive","base","url",archive=True,archive_max_depth_blocks=100_000)
        ep.last_head=200_000
        pool=RpcPool([ep],transport=lambda *args:seen.append(args) or {"result":"0x"},sleep=lambda _:None)
        with self.assertRaises(RpcCallError):
            pool.call("base","eth_call",[{},"0xc350"],retries=0)
        self.assertEqual(seen,[])
        pool.close()

    def test_historical_state_read_methods_remain_archive_guarded(self):
        seen=[]
        ep=Endpoint("public","base","url",capabilities={"eth_getCode"},archive=True,
                    archive_max_depth_blocks=100_000)
        ep.last_head=200_000
        pool=RpcPool([ep],transport=lambda *args:seen.append(args) or {"result":"0x"},sleep=lambda _:None)
        with self.assertRaises(RpcCallError):
            pool.call("base","eth_getCode",["0x"+"1"*40,"0x1"],retries=0)
        self.assertEqual(seen,[])
        pool.close()

    def test_archive_exact_verified_block_survives_head_growth_but_not_older(self):
        seen=[]
        ep=Endpoint("archive","base","url",archive=True,archive_max_depth_blocks=100_000,capabilities={"eth_call"},
                    archive_probe_block=51_666_924)
        ep.last_head=52_500_000
        pool=RpcPool([ep],transport=lambda _u,_req,_t:seen.append(1) or {"result":"0x12"},sleep=lambda _:None)
        exact=pool.call("base","eth_call",[{},"0x3145fec"],retries=0)
        self.assertEqual(exact,"0x12")
        with self.assertRaises(RpcCallError):
            pool.call("base","eth_call",[{},"0x3145feb"],retries=0)
        self.assertEqual(len(seen),1)
        pool.close()

    def test_blockscout_get_logs_path_allowlist_and_meta_preserve_raw_page(self):
        from unittest.mock import patch
        from urllib.request import Request
        body={"status":"1","message":"OK","result":[{"blockNumber":"0x10"}]}
        requests=[]
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self,*_): self.close()
        def fake_open(req,timeout):
            requests.append(req)
            return Response(json.dumps(body).encode())
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"ledger.json"
            pool=RpcPool([],ledger_path=ledger,sleep=lambda _:None)
            params={"module":"logs","action":"getLogs","address":"0x"+"1"*40,
                    "fromBlock":"1","toBlock":"2","topic0":"0xabc","page":"3","offset":"100"}
            with patch("urllib.request.urlopen",side_effect=fake_open):
                result=pool.get_blockscout_logs("base",params["address"],params,api="etherscan",return_meta=True)
            self.assertEqual(result["body"],body)
            self.assertEqual(result["provider"],"blockscout_base")
            self.assertTrue(result["request_id"] and result["attempt_id"])
            req=requests[0]
            self.assertTrue(req.full_url.startswith("https://base.blockscout.com/api?"))
            self.assertEqual(req.get_header("User-agent"),"Mozilla/5.0 base-research/0.1")
            page={"block_number":123,"index":7,"items_count":50}
            with patch("urllib.request.urlopen",side_effect=fake_open):
                paged=pool.get_blockscout_logs("base",params["address"],page,api="v2",return_meta=True)
            self.assertEqual(paged["body"],body)
            self.assertEqual(paged["provider"],"blockscout_base")
            self.assertIn("block_number=123&index=7&items_count=50",requests[1].full_url)
            with self.assertRaises(ValueError): pool.get_json("base","https://evil.invalid/api",{})
            pool.close()

    def test_direct_transport_bypass_is_rejected_by_lint_rule(self):
        from research.base.rpc_direct_lint import direct_access_lines
        self.assertEqual(direct_access_lines("value = 1\nurllib.request.urlopen(url)"),[2])
        self.assertEqual(direct_access_lines("pool.call('base', 'eth_blockNumber')"),[])

    def test_http_status_is_reported_without_url_or_body(self):
        def failed(url, req, timeout):
            raise HTTPError(url, 400, "bad request", {}, None)
        pool = RpcPool([Endpoint("mock", "base", "https://secret/key",capabilities={"eth_getLogs"})],
                       transport=failed, sleep=lambda _: None)
        with self.assertRaises(RpcCallError) as ctx:
            pool.call("base", "eth_getLogs", retries=0)
        self.assertIn("HTTPError_400", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception))
        pool.close()

    def test_utc_day_restart_resets_daily_and_retains_monthly_usage(self):
        with RetainedTempDir() as tmp:
            now = [datetime(2026, 10, 8, 23, 59, 0, tzinfo=timezone.utc)]
            path = Path(tmp) / "usage.json"
            endpoint = Endpoint("mock", "base", "url")
            pool = RpcPool([endpoint], ledger_path=path,
                           transport=lambda *_: {"result": "ok"}, sleep=lambda _: None,
                           clock=lambda: now[0])
            pool.call("base", "eth_blockNumber")
            pool.close()

            now[0] = datetime(2026, 10, 9, 0, 1, 0, tzinfo=timezone.utc)
            restarted = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path,
                                transport=lambda *_: {"result": "ok"}, sleep=lambda _: None,
                                clock=lambda: now[0])
            group = restarted._group_usage(restarted.endpoints[0])
            endpoint_usage = restarted._endpoint_usage(restarted.endpoints[0])
            self.assertEqual(group["day_cu"], 0)
            self.assertEqual(group["month_cu"], 10)
            self.assertEqual(endpoint_usage["day_calls"], 0)
            self.assertEqual(endpoint_usage["month_calls"], 1)
            restarted.call("base", "eth_blockNumber")
            group = restarted._group_usage(restarted.endpoints[0])
            self.assertEqual(group["day_cu"], 10)
            self.assertEqual(group["month_cu"], 20)
            restarted.close()

    def test_long_running_pool_resets_day_and_month_at_utc_month_rollover(self):
        now = [datetime(2026, 10, 31, 23, 59, 0, tzinfo=timezone.utc)]
        ep = Endpoint("mock", "base", "url", monthly_cu_limit=10)
        pool = RpcPool([ep], transport=lambda *_: {"result": "ok"},
                       sleep=lambda _: None, clock=lambda: now[0])
        pool.call("base", "eth_blockNumber")
        now[0] = datetime(2026, 11, 1, 0, 1, 0, tzinfo=timezone.utc)
        pool.call("base", "eth_blockNumber")
        group = pool._group_usage(ep)
        endpoint_usage = pool._endpoint_usage(ep)
        self.assertEqual(group["day_cu"], 10)
        self.assertEqual(group["month_cu"], 10)
        self.assertEqual(endpoint_usage["day_calls"], 1)
        self.assertEqual(endpoint_usage["month_calls"], 1)
        self.assertEqual(ep.rps, 0.5)
        pool.close()

    def test_unpriced_allowlisted_method_is_unknown_and_rate_limited(self):
        with RetainedTempDir() as tmp:
            path = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "url", monthly_cu_limit=1000)],
                           ledger_path=path, transport=lambda *_: {"result": "ok"},
                           sleep=lambda _: None)
            with patch("research.base.rpc_pool.READ_METHODS",
                       frozenset({"future_read"})):
                self.assertEqual(pool.call("base", "future_read"), "ok")
            row = json.loads(path.read_text())[0]
            self.assertEqual(row["cu_estimate_state"], "unknown_for_unpriced_methods")
            self.assertEqual(row["unpriced_methods"], ["future_read"])
            self.assertIsNone(row["ledger_monthly_quota_pct_estimate"])
            self.assertTrue(row["warning"])
            self.assertTrue(row["rate_throttled"])
            pool.close()

    def test_unknown_quota_is_marked_unknown(self):
        pool = RpcPool([Endpoint("public", "base", "https://public", monthly_cu_limit=None)],
                       transport=lambda *_: {"result": "ok"}, sleep=lambda _: None)
        self.assertEqual(pool.call("base", "eth_chainId"), "ok")
        self.assertEqual(pool.endpoints[0].quota_state, "unknown")
        pool.close()

    def test_from_env_does_not_disable_op_public_or_alchemy(self):
        with RetainedTempDir() as tmp:
            ledger=Path(tmp)/"usage.json"
            with patch("research.base.rpc_pool.read_env_file",return_value={"RPC_OP_ALCHEMY_HTTP":"https://redacted"}):
                pool=RpcPool.from_env(env_path=Path(tmp)/"unused.env",ledger_path=ledger,start_rps=.5)
            enabled={e.alias:e for e in pool.endpoints if e.chain=="optimism"}
            self.assertIn("op_public",enabled)
            self.assertIn("op_publicnode",enabled)
            self.assertIn("alchemy_op",enabled)
            self.assertTrue(all(e.disabled_reason is None for e in enabled.values()))
            self.assertTrue(all(e.expected_chain_id==10 for e in enabled.values()))
            pool.close()

    def test_chain_mismatch_fails_closed_and_rotates_to_expected_chain(self):
        seen = []
        def fake(url, req, timeout):
            seen.append((url, req["method"]))
            if req["method"] == "eth_chainId":
                return {"result": "0x2105" if url == "wrong" else "0xa"}
            return {"result": "0xabc"}
        wrong = Endpoint("misconfigured", "optimism", "wrong", expected_chain_id=10)
        correct = Endpoint("public", "optimism", "right", monthly_cu_limit=None,
                           expected_chain_id=10)
        pool = RpcPool([wrong, correct], transport=fake, sleep=lambda _: None)
        self.assertEqual(pool.call("optimism", "eth_blockNumber", retries=1), "0xabc")
        self.assertEqual(wrong.disabled_reason, "chain_id_mismatch")
        self.assertEqual([m for u, m in seen if u == "wrong"], ["eth_chainId"])
        self.assertEqual(correct.verified_chain_id, 10)
        pool.close()


if __name__ == "__main__":
    unittest.main()
