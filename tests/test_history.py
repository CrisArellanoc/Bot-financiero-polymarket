import unittest
from market_history import MissingResolutionStatus, normalize_resolved


def event():
    return {'id': 'e1', 'slug': 'btc-updown-5m-0', 'eventMetadata': {'priceToBeat': 100, 'finalPrice': 101},
            'markets': [{'id': 'm1', 'conditionId': 'c1', 'slug': 'btc-updown-5m-0',
                         'endDate': '1970-01-01T00:05:00Z', 'outcomes': '["Down","Up"]',
                         'outcomePrices': '["0","1"]', 'clobTokenIds': '["10","20"]',
                         'description': 'Synthetic rules', 'closed': True, 'umaResolutionStatus': 'resolved',
                         'closedTime': '1970-01-01T00:06:00Z'}]}


class HistoryTests(unittest.TestCase):
    def test_final_label_and_observation_time(self):
        r = normalize_resolved(event(), '1970-01-01T00:10:00Z')
        self.assertEqual(r['outcome'], 'Up')
        self.assertEqual(r['target_price_difference'], 1)
        self.assertEqual(r['metadata_first_observed_at'], '1970-01-01T00:10:00Z')

    def test_price_at_one_is_not_resolution(self):
        e = event()
        e['markets'][0]['umaResolutionStatus'] = 'proposed'
        with self.assertRaises(ValueError): normalize_resolved(e, '1970-01-01T00:10:00Z')

    def test_missing_gamma_status_requires_same_closed_clob_market(self):
        sample = event()
        entry = sample['markets'][0]
        entry.pop('umaResolutionStatus')
        entry['conditionId'] = condition_id = '0x' + 'a' * 64
        observed = '1970-01-01T00:10:00Z'
        with self.assertRaises(MissingResolutionStatus):
            normalize_resolved(sample, observed)

        confirmed = {
            'condition_id': condition_id, 'closed': True, 'accepting_orders': False,
            'tokens': [
                {'outcome': 'Up', 'token_id': '20', 'winner': True},
                {'outcome': 'Down', 'token_id': '10', 'winner': False},
            ],
        }
        record = normalize_resolved(sample, observed, clob_market=confirmed)
        self.assertEqual(record['outcome'], 'Up')
        self.assertEqual(record['finality_evidence'], 'Gamma + CLOB')
        for disagreement in (
            {'closed': False}, {'accepting_orders': True}, {'condition_id': 'otro'},
            {'tokens': [{**token, 'winner': not token['winner']} for token in confirmed['tokens']]},
            {'tokens': [{**token, 'token_id': '30'} for token in confirmed['tokens']]},
        ):
            with self.subTest(disagreement=disagreement), self.assertRaises(ValueError):
                normalize_resolved(sample, observed, clob_market={**confirmed, **disagreement})

        entry['umaResolutionStatus'] = 'disputed'
        with self.assertRaises(ValueError):
            normalize_resolved(sample, observed, clob_market=confirmed)

    def test_mismatch_and_missing_prices(self):
        for metadata in ({'priceToBeat': 100, 'finalPrice': 99}, {}, {'priceToBeat': 100, 'finalPrice': float('nan')}):
            e = event()
            e['eventMetadata'] = metadata
            with self.assertRaises(ValueError): normalize_resolved(e, '1970-01-01T00:10:00Z')

    def test_tie_is_up_and_future_close_rejected(self):
        e = event()
        e['eventMetadata']['finalPrice'] = 100
        self.assertEqual(normalize_resolved(e, '1970-01-01T00:10:00Z')['outcome'], 'Up')
        with self.assertRaises(ValueError): normalize_resolved(e, '1970-01-01T00:05:30Z')


if __name__ == '__main__': unittest.main()
