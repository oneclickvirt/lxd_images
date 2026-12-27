from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from batched_image_tests import batch_matrix, validate_batch

class Batches(unittest.TestCase):
    def test_catalog_larger_than_host_limit_is_partitioned_without_loss(self):
        rows=[{'image':f'image{i}.zip','arch':'amd64','runner':'ubuntu-24.04','tag':'old','size':1} for i in range(300)]
        rows += [{'image':f'arm{i}.zip','arch':'arm64','runner':'ubuntu-24.04-arm','tag':'old','size':1} for i in range(79)]
        value=batch_matrix({'include':rows})['include']
        self.assertLessEqual(len(value),256)
        self.assertEqual(sum(len(row['assets']) for row in value),379)
        self.assertTrue(all(len(row['assets'])<=6 for row in value))
        self.assertEqual(sum(row['arch']=='arm64' for row in value),14)

    def test_small_catalog_keeps_single_asset_contract(self):
        value={'include':[{'image':'one.zip','arch':'amd64'}]}
        self.assertEqual(batch_matrix(value)['include'][0]['assets'],value['include'])

    def test_unknown_architecture_is_not_silently_discarded(self):
        with self.assertRaises(ValueError):
            batch_matrix({'include':[{'image':'other.zip','arch':'other'}]})

    def test_failed_asset_keeps_validating_later_images(self):
        items=[{'image':'a.zip','tag':'x','size':1},{'image':'b.zip','tag':'x','size':1}]
        with patch('batched_image_tests.subprocess.run',side_effect=OSError('offline')) as run:
            with self.assertRaises(SystemExit):
                validate_batch(items,'oneclickvirt/fixture','incus',object)
            self.assertEqual(run.call_count,2)

if __name__=='__main__':unittest.main()
