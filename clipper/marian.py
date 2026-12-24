"""Opus-MT translation models: one for each language pair, small and natural. Converted on this computer to the format of CTranslate2."""
from __future__ import annotations

import json
import math
import re
import struct
import unicodedata
from pathlib import Path

import numpy as np

FILES = ("config.json", "source.spm", "vocab.json", "model.safetensors")
# name: (repository of Helsinki-NLP, revision, fingerprint and size of each of the files above)
MODELS = {
    "en-es": ("opus-mt-tc-big-en-es", "8f4d4924189681076e9c642b2fd85278d793fd4d", (
        ("40cf2a78774927cd8374514a73c96a3fc2285748fae1bcdfe197e1dc1cc54692", 1_076),
        ("b1763341d3a71262ed5aacc3f8287d3c3c2f2ae82295e11d03aea80879c98009", 804_235),
        ("ee2728c5deb7c2dbe255df52b02b45285fda8a7c4dafc236e6d2af5dbeab5a36", 1_378_022),
        ("1cc0d454aed713ccd07b4cb7801f08f72c1f885c79c6fd76d2b0d99ea0d3cd2b", 465_549_630))),
    "en-fr": ("opus-mt-tc-big-en-fr", "6e062862ced6f5622a589ab2aadc2a1d4978db78", (
        ("ac35de27c1645637a46d3b2f41052365ef52a7c23e169719629381f6b1fb025c", 1_076),
        ("18bb5a422a53a0bd699b005c8086cbd58a85c4be427fd57ca687c958588edcc9", 802_408),
        ("2994b7def69d6495d8f02369b57e3f04e2474f76ce64eda2921643e1f76fef41", 1_332_010),
        ("5c88b4f7a63934b8be72372b86661e616227c20be4b75612eeee7dca96494217", 461_429_130))),
    "en-it": ("opus-mt-tc-big-en-it", "592d2cfb0797867f1dd223e49141de051faa65c7", (
        ("5861e40439bcde373a169f2d14c495d0f966276d7188375e040267168bdeceb2", 1_076),
        ("50e828d41b3ea6c89ef4c3312cb74ba3d942f4d313ec19c5115aa535cb5ba286", 802_852),
        ("9766cd57e5d252f2b905fff26fdb8c9b2d1f7b29dd9e1fffdffecf723980a394", 1_339_648),
        ("5c8e2b4c7c161fb30cb609818d187101697d06e5c6265700adfa91126478b6d1", 464_309_380))),
    "en-pt": ("opus-mt-tc-big-en-pt", "9f2863d807ecf91a374bdbecb8d01e402e90622e", (
        ("ca76b1818f066007e94fb2519c0752320cee36a5d4947bf7ef4477c845feacc5", 1_076),
        ("7a7fcf812cf03a5785daa35d4932bbbe69e7e605c0fe56fce5a3f731d6c355aa", 802_741),
        ("dad10ad0acbf34ad92af16cb37fd71732d2b73851274698d58c5439386b506a1", 1_380_764),
        ("f1772ec97f6cb5b942bb6a5555a04272960a228a523f7ed47e24014236aa1716", 465_035_080))),
    "en-ca": ("opus-mt-tc-big-en-cat_oci_spa", "5cac42084e8c40e179cbc83840c5e256319c2664", (
        ("245ccd63c9c3837535ce89c1d0ac4c9ffbf720cceca28724867f1bfe6afddc19", 1_076),
        ("80a586743ff7dccadac4e1839fbc31698a16c5aadec719c5d0d0ad2667cf6b38", 802_599),
        ("07a9d650edeba1c0cf6d608abdb56fbd9b74978cecd2e9afc32365473ed24bb6", 1_363_557),
        ("faa55f4c5e0716ff4e80689e82cc895f493efe72300dae457f4ff5053ded9078", 464_797_280))),
    "en-hu": ("opus-mt-tc-big-en-hu", "26a12a751fa08f3ea33d690a7bd0acd48971ed24", (
        ("e3e55398614f0f8b56f6a45ee2aa2a8ae79a8ca0ae636c8d952af3671d22c9ad", 1_076),
        ("3850fefdba11c1abc87aacd021530c977b26f095dc6f800a674baa112513208d", 794_916),
        ("1c31c8794969f31e3e6fb56e6891082489a3ccea693cf9ff3fed789bf496f10c", 1_501_628),
        ("0d378ee6c909069c21cc4f435d7c6055d6aa91ea3f35d4c29aaaf0eb390d2ddb", 469_538_930))),
    "en-fi": ("opus-mt-tc-big-en-fi", "8e570bbad861fb72104883353cf307ce1fe7b5e0", (
        ("dbdad900a2d6f1dbe74a6045a1e3d8e216d7c62fc99dfa07850a47b9b5d5c1b5", 1_076),
        ("a4eeca5b2be408db6354e253f879a314dff03a08742530272bd4461336df2417", 797_685),
        ("f68e1abac509ab7c485f342b1dc964d0056088c2e3bf25366fee72de8c7a2f3d", 1_460_003),
        ("3952afc9376069a5e6b7057d41c531b0da8de0b65d5ae9f0db012b03709fe58b", 471_334_730))),
    "en-et": ("opus-mt-tc-big-en-et", "6db2922a7cb505df729e0b75e0980e591b5570bc", (
        ("c0ea263108ed18867ea4dd0ee9df0c3a39f695acc75d326c0e34079ec52bfb60", 1_076),
        ("c0280a42a281bf4af6e4dd0dcf9e64d82e7d647de7dbf43a91fae834d98bf90a", 794_590),
        ("7722fac7a3cbe5d37125fe48b169b6275940d4fdf9f081d87ed883473f5aba82", 1_432_229),
        ("db3ccdcf55ba40c0f23f7efdd18dbb5c4fccfab5fe7f4362635ea2ac8e090f8f", 470_248_230))),
    "en-lv": ("opus-mt-tc-big-en-lv", "ab7643b9b00a02b4495ad5925ba5e3d0d0f938e5", (
        ("f32c1d49ac0bd361007b4071d53c60302cfffb401bdf7bc2551ce0e9bea668bc", 1_076),
        ("94634cc0b00a2a1e0e2e4317cc0a49d0154d835f7951425e45be15c72ba21417", 798_014),
        ("a80065af55e815ca39bdac3ecb723bb866d37b62c1bea4fd8142fc960e55af1a", 1_533_412),
        ("48e4aeec9ddacc002472c8e5326cca6fbe0022b7ec2bbbaa409729cfac1ea4b7", 472_255_180))),
    "en-lt": ("opus-mt-tc-big-en-lt", "2e08d64d805b30cdcf8e31ad8158f4f9b30da230", (
        ("7fd0a355cba2341a438ca7b4a753a04bd04f0b7d7038b6dfe353af4dab13b5b7", 1_076),
        ("7c494c9df0fb537038a2f1fbd7794dd83e859745dae7a9b512c2263338d86177", 801_213),
        ("67cef71162ed4acf185ade0ac46e74081dd5f8849553f33e63032cafaf0523ae", 1_505_662),
        ("a43056a66262bb51b0057044fbbdafc126aef83cd7e75429e6ab44d3456504a4", 472_827_130))),
    "en-nordic": ("opus-mt-tc-big-en-gmq", "2f5da939880f7b69e9b5142074474b74889b8685", (
        ("fd124e1ba447d7def15b1cc85fccb0d83a6add0e032d7e0f3db09b095d1cd441", 1_076),
        ("05f3dec886e0b8ce55a962aa0f1c747b9606c6068d76e3e840ed9a0d2b64ce57", 794_427),
        ("6ba9ec351c453286a43b8a9fda6664b6e1daf2c1121b40de515d7812425418b8", 1_338_331),
        ("be1b2a7a2e8d7e85e129735bed91227365f059e710211270691102673f9e6189", 464_811_630))),
    "en-cs": ("opus-mt-tc-big-en-ces_slk", "170aa4ed3f0ed7f6315f4b2f917b390081c8a969", (
        ("2bef29373fb39e151b602aec60a3b4ff0f20163e17f5f4d7a2156eca1cae30e7", 1_076),
        ("adabb94ecde18c3b7d9af17fc922f206cae6f880d8cd6df24b6b629594f5dd29", 796_504),
        ("cecdd09b26efcff7f4e44dcd4feeb41e1b509ec166f6654129c7f8c2cfc88ea1", 1_506_778),
        ("4aa382859f243cf69cae2b140830d5316199185822b58cf68139fab950824e77", 471_035_430))),
    "fr-en": ("opus-mt-tc-big-fr-en", "5fa3b3c9fa3bcd65fbf31206c3ec7419c9d9cd7d", (
        ("ac35de27c1645637a46d3b2f41052365ef52a7c23e169719629381f6b1fb025c", 1_076),
        ("622a0fef37ea7c6d7cd4a6530c2279d4688987c5417bba26fba9ae416f8b7758", 819_955),
        ("2994b7def69d6495d8f02369b57e3f04e2474f76ce64eda2921643e1f76fef41", 1_332_010),
        ("1e9d73c1af19660aad2e0733e12f8d06745eb54c77f48bae4831e377ccaf6d6e", 461_429_130))),
    "hu-en": ("opus-mt-tc-big-hu-en", "c184817a80146c4e315c97ae18e59d1fe84972bb", (
        ("e3e55398614f0f8b56f6a45ee2aa2a8ae79a8ca0ae636c8d952af3671d22c9ad", 1_076),
        ("b5d97cc1e75ab4fec33b9dc0490f078329057d0ab37069ea086394c2be10c0ac", 834_496),
        ("1c31c8794969f31e3e6fb56e6891082489a3ccea693cf9ff3fed789bf496f10c", 1_501_628),
        ("b421a78c412de4f51958aff3e39d2eb4e296081d7bce7f1615b6f841f449c56b", 469_538_930))),
    "west-romance": ("opus-mt-tc-bible-big-deu_eng_fra_por_spa-roa", "6a9812daab8098ad194efedc4790f1031f28ab04", (
        ("6c48a7a9adaa4b775736b33c8dd03f8790850fa531f9fe30b99a1166c89d2540", 1_104),
        ("edf450236bf419f104f9008e203a421dd1adb8c2dc68da16b7ae6e0e456bae2c", 807_299),
        ("9d19d17d28e2251bf488d8e2ec90eb840f6fd210ec1116b2fe5929e3b46e2b1c", 1_117_212),
        ("9927de7a0b8c89789a104e8008197394bf188637d91bf0322b43668a0158fdbc", 891_500_720))),
    "romance-en": ("opus-mt-tc-bible-big-roa-en", "4d4757865ab116b39daa3b4ca3cfe1e7daf43cbe", (
        ("524b5b5add784e2c8cdcfb89beb5695df328e51b705688b1d23eb881d79bf4e0", 1_087),
        ("adda68b5bfa9a3dd63794193af5423933eb86896aa2be1f4f8a750994dbee140", 808_605),
        ("73a3f6c2d9de47e128ae1109ad39a7657e5e316e77308e5ecad3374015bd6b80", 1_370_666),
        ("4266334d15e1d8b427aabd21d68c4c73b1feab2dd7a0160b4651b1663751a3b0", 933_103_420))),
}
FILES = ("config.json", "source.spm", "vocab.json", "model.safetensors")
# name: (repository of Helsinki-NLP, revision, fingerprint and size of each of the files above)
MODELS = {
    "en-es": ("opus-mt-tc-big-en-es", "8f4d4924189681076e9c642b2fd85278d793fd4d", (
        ("40cf2a78774927cd8374514a73c96a3fc2285748fae1bcdfe197e1dc1cc54692", 1_076),
        ("b1763341d3a71262ed5aacc3f8287d3c3c2f2ae82295e11d03aea80879c98009", 804_235),
        ("ee2728c5deb7c2dbe255df52b02b45285fda8a7c4dafc236e6d2af5dbeab5a36", 1_378_022),
        ("1cc0d454aed713ccd07b4cb7801f08f72c1f885c79c6fd76d2b0d99ea0d3cd2b", 465_549_630))),
    "en-fr": ("opus-mt-tc-big-en-fr", "6e062862ced6f5622a589ab2aadc2a1d4978db78", (
        ("ac35de27c1645637a46d3b2f41052365ef52a7c23e169719629381f6b1fb025c", 1_076),
        ("18bb5a422a53a0bd699b005c8086cbd58a85c4be427fd57ca687c958588edcc9", 802_408),
        ("2994b7def69d6495d8f02369b57e3f04e2474f76ce64eda2921643e1f76fef41", 1_332_010),
        ("5c88b4f7a63934b8be72372b86661e616227c20be4b75612eeee7dca96494217", 461_429_130))),
    "en-it": ("opus-mt-tc-big-en-it", "592d2cfb0797867f1dd223e49141de051faa65c7", (
        ("5861e40439bcde373a169f2d14c495d0f966276d7188375e040267168bdeceb2", 1_076),
        ("50e828d41b3ea6c89ef4c3312cb74ba3d942f4d313ec19c5115aa535cb5ba286", 802_852),
        ("9766cd57e5d252f2b905fff26fdb8c9b2d1f7b29dd9e1fffdffecf723980a394", 1_339_648),
        ("5c8e2b4c7c161fb30cb609818d187101697d06e5c6265700adfa91126478b6d1", 464_309_380))),
    "en-pt": ("opus-mt-tc-big-en-pt", "9f2863d807ecf91a374bdbecb8d01e402e90622e", (
        ("ca76b1818f066007e94fb2519c0752320cee36a5d4947bf7ef4477c845feacc5", 1_076),
        ("7a7fcf812cf03a5785daa35d4932bbbe69e7e605c0fe56fce5a3f731d6c355aa", 802_741),
        ("dad10ad0acbf34ad92af16cb37fd71732d2b73851274698d58c5439386b506a1", 1_380_764),
        ("f1772ec97f6cb5b942bb6a5555a04272960a228a523f7ed47e24014236aa1716", 465_035_080))),
    "en-ca": ("opus-mt-tc-big-en-cat_oci_spa", "5cac42084e8c40e179cbc83840c5e256319c2664", (
        ("245ccd63c9c3837535ce89c1d0ac4c9ffbf720cceca28724867f1bfe6afddc19", 1_076),
        ("80a586743ff7dccadac4e1839fbc31698a16c5aadec719c5d0d0ad2667cf6b38", 802_599),
        ("07a9d650edeba1c0cf6d608abdb56fbd9b74978cecd2e9afc32365473ed24bb6", 1_363_557),
        ("faa55f4c5e0716ff4e80689e82cc895f493efe72300dae457f4ff5053ded9078", 464_797_280))),
    "en-hu": ("opus-mt-tc-big-en-hu", "26a12a751fa08f3ea33d690a7bd0acd48971ed24", (
        ("e3e55398614f0f8b56f6a45ee2aa2a8ae79a8ca0ae636c8d952af3671d22c9ad", 1_076),
        ("3850fefdba11c1abc87aacd021530c977b26f095dc6f800a674baa112513208d", 794_916),
        ("1c31c8794969f31e3e6fb56e6891082489a3ccea693cf9ff3fed789bf496f10c", 1_501_628),
        ("0d378ee6c909069c21cc4f435d7c6055d6aa91ea3f35d4c29aaaf0eb390d2ddb", 469_538_930))),
    "en-fi": ("opus-mt-tc-big-en-fi", "8e570bbad861fb72104883353cf307ce1fe7b5e0", (
        ("dbdad900a2d6f1dbe74a6045a1e3d8e216d7c62fc99dfa07850a47b9b5d5c1b5", 1_076),
        ("a4eeca5b2be408db6354e253f879a314dff03a08742530272bd4461336df2417", 797_685),
        ("f68e1abac509ab7c485f342b1dc964d0056088c2e3bf25366fee72de8c7a2f3d", 1_460_003),
        ("3952afc9376069a5e6b7057d41c531b0da8de0b65d5ae9f0db012b03709fe58b", 471_334_730))),
    "en-et": ("opus-mt-tc-big-en-et", "6db2922a7cb505df729e0b75e0980e591b5570bc", (
        ("c0ea263108ed18867ea4dd0ee9df0c3a39f695acc75d326c0e34079ec52bfb60", 1_076),
        ("c0280a42a281bf4af6e4dd0dcf9e64d82e7d647de7dbf43a91fae834d98bf90a", 794_590),
        ("7722fac7a3cbe5d37125fe48b169b6275940d4fdf9f081d87ed883473f5aba82", 1_432_229),
        ("db3ccdcf55ba40c0f23f7efdd18dbb5c4fccfab5fe7f4362635ea2ac8e090f8f", 470_248_230))),
    "en-lv": ("opus-mt-tc-big-en-lv", "ab7643b9b00a02b4495ad5925ba5e3d0d0f938e5", (
        ("f32c1d49ac0bd361007b4071d53c60302cfffb401bdf7bc2551ce0e9bea668bc", 1_076),
        ("94634cc0b00a2a1e0e2e4317cc0a49d0154d835f7951425e45be15c72ba21417", 798_014),
        ("a80065af55e815ca39bdac3ecb723bb866d37b62c1bea4fd8142fc960e55af1a", 1_533_412),
        ("48e4aeec9ddacc002472c8e5326cca6fbe0022b7ec2bbbaa409729cfac1ea4b7", 472_255_180))),
    "en-lt": ("opus-mt-tc-big-en-lt", "2e08d64d805b30cdcf8e31ad8158f4f9b30da230", (
        ("7fd0a355cba2341a438ca7b4a753a04bd04f0b7d7038b6dfe353af4dab13b5b7", 1_076),
        ("7c494c9df0fb537038a2f1fbd7794dd83e859745dae7a9b512c2263338d86177", 801_213),
        ("67cef71162ed4acf185ade0ac46e74081dd5f8849553f33e63032cafaf0523ae", 1_505_662),
        ("a43056a66262bb51b0057044fbbdafc126aef83cd7e75429e6ab44d3456504a4", 472_827_130))),
    "en-nordic": ("opus-mt-tc-big-en-gmq", "2f5da939880f7b69e9b5142074474b74889b8685", (
        ("fd124e1ba447d7def15b1cc85fccb0d83a6add0e032d7e0f3db09b095d1cd441", 1_076),
        ("05f3dec886e0b8ce55a962aa0f1c747b9606c6068d76e3e840ed9a0d2b64ce57", 794_427),
        ("6ba9ec351c453286a43b8a9fda6664b6e1daf2c1121b40de515d7812425418b8", 1_338_331),
        ("be1b2a7a2e8d7e85e129735bed91227365f059e710211270691102673f9e6189", 464_811_630))),
    "en-cs": ("opus-mt-tc-big-en-ces_slk", "170aa4ed3f0ed7f6315f4b2f917b390081c8a969", (
        ("2bef29373fb39e151b602aec60a3b4ff0f20163e17f5f4d7a2156eca1cae30e7", 1_076),
        ("adabb94ecde18c3b7d9af17fc922f206cae6f880d8cd6df24b6b629594f5dd29", 796_504),
        ("cecdd09b26efcff7f4e44dcd4feeb41e1b509ec166f6654129c7f8c2cfc88ea1", 1_506_778),
        ("4aa382859f243cf69cae2b140830d5316199185822b58cf68139fab950824e77", 471_035_430))),
    "hu-en": ("opus-mt-tc-big-hu-en", "c184817a80146c4e315c97ae18e59d1fe84972bb", (
        ("e3e55398614f0f8b56f6a45ee2aa2a8ae79a8ca0ae636c8d952af3671d22c9ad", 1_076),
        ("b5d97cc1e75ab4fec33b9dc0490f078329057d0ab37069ea086394c2be10c0ac", 834_496),
        ("1c31c8794969f31e3e6fb56e6891082489a3ccea693cf9ff3fed789bf496f10c", 1_501_628),
        ("b421a78c412de4f51958aff3e39d2eb4e296081d7bce7f1615b6f841f449c56b", 469_538_930))),
    "tr-en": ("opus-mt-tc-big-tr-en", "2261c8fc7b1af59caee87f8ff0ecf3fbccfe8391", (
        ("9e03c439d75b5166feb31a01eeedb2befdc01eb41b3541ce37dc8e61eebd9d93", 1_076),
        ("a6946a00a5cbd04044bb1c25b48ea798561a2fd12d872e5d1452bdc3dc076e77", 833_378),
        ("01ef522455d2bf22b0716416ee34688cc2b3f5fa257f742665d21b6acc450ac1", 1_501_287),
        ("fbb0eb4c56cf9a6248adbda79c2bbce72cd8969b4b794fbbc434d4b7d995549d", 469_717_280))),
    "west-romance": ("opus-mt-tc-bible-big-deu_eng_fra_por_spa-roa", "6a9812daab8098ad194efedc4790f1031f28ab04", (
        ("6c48a7a9adaa4b775736b33c8dd03f8790850fa531f9fe30b99a1166c89d2540", 1_104),
        ("edf450236bf419f104f9008e203a421dd1adb8c2dc68da16b7ae6e0e456bae2c", 807_299),
        ("9d19d17d28e2251bf488d8e2ec90eb840f6fd210ec1116b2fe5929e3b46e2b1c", 1_117_212),
        ("9927de7a0b8c89789a104e8008197394bf188637d91bf0322b43668a0158fdbc", 891_500_720))),
    "romance-en": ("opus-mt-tc-bible-big-roa-en", "4d4757865ab116b39daa3b4ca3cfe1e7daf43cbe", (
        ("524b5b5add784e2c8cdcfb89beb5695df328e51b705688b1d23eb881d79bf4e0", 1_087),
        ("adda68b5bfa9a3dd63794193af5423933eb86896aa2be1f4f8a750994dbee140", 808_605),
        ("73a3f6c2d9de47e128ae1109ad39a7657e5e316e77308e5ecad3374015bd6b80", 1_370_666),
        ("4266334d15e1d8b427aabd21d68c4c73b1feab2dd7a0160b4651b1663751a3b0", 933_103_420))),
}
_KIND = {"F16": np.float16, "F32": np.float32}


class _Tensors:
    """A .safetensors file, read piece by piece."""

    def __init__(self, f: Path):
        self.raw = np.memmap(f, np.uint8, "r")
        n = struct.unpack("<Q", self.raw[:8].tobytes())[0]
        self.head, self.at = json.loads(self.raw[8:8 + n].tobytes()), 8 + n

    def __contains__(self, k: str) -> bool:
        return k in self.head

    def __getitem__(self, k: str) -> np.ndarray:
        h = self.head[k]
        a, b = h["data_offsets"]
        return np.frombuffer(self.raw[self.at + a:self.at + b], _KIND[h["dtype"]]).reshape(h["shape"]).astype(np.float32)


_ROMANCE = {"ro": "ron", "es": "spa", "fr": "fra", "it": "ita", "pt": "pob", "ca": "cat"}
_ENGLISH = {**{x: (f"en-{x}", "") for x in ("es", "fr", "it", "hu", "fi", "et", "lv", "lt")}, "pt": ("en-pt", "pob"), "ca": ("en-ca", "cat"), "cs": ("en-cs", "ces"), "sk": ("en-cs", "slk"),
            "da": ("en-nordic", "dan"), "sv": ("en-nordic", "swe"), "no": ("en-nordic", "nob")}


def choose(src: str, to: str) -> tuple[str, str] | None:
    """(the model for this pair of languages, the target it has to be told), if there is one that translates better than the general model."""
    if src == "en" and to in _ENGLISH:
        return _ENGLISH[to]
    if src in ("en", "de", "fr", "es", "pt") and to in _ROMANCE:  # from English too, for Romanian: the model made only for it does not know "și"
        return "west-romance", _ROMANCE[to]
    if to == "en":
        name = {"hu": "hu-en", "tr": "tr-en"}.get(src) or ("romance-en" if src in ("ro", "es", "it", "pt", "fr", "ca", "gl") else "")
        return (name, "") if name else None
    return None


def text(pieces: list[str]) -> str:
    """Sentence pieces to text. Not with the model's own decoder: it does not know every piece. Rare letters come as bytes."""
    s = "".join(pieces).replace("▁", " ")
    return re.sub(r"(?:<0x[0-9A-F]{2}>)+", lambda m: bytes.fromhex(m[0].replace("<0x", "").replace(">", "")).decode("utf-8", "ignore"), s).strip()


def plain(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c)).lower()


def best(found: list[list[str]]) -> str:
    """The likeliest translation; if the same one is also there with more accents, that one."""
    all_ = [text(x) for x in found]
    same = [x for x in all_ if plain(x) == plain(all_[0])]
    return max(same, key=lambda x: sum(ord(c) > 127 for c in x))


def convert(src: Path, dst: Path) -> None:
    """src holds config.json, vocab.json and model.safetensors from Hugging Face; dst gets the model with 8-bit weights."""
    from ctranslate2.converters.utils import fuse_linear
    from ctranslate2.specs.common_spec import Activation, LinearSpec
    from ctranslate2.specs.transformer_spec import TransformerSpec
    c, w = json.loads((src / "config.json").read_text("utf-8")), _Tensors(src / "model.safetensors")
    how = {"relu": Activation.RELU, "swish": Activation.SWISH, "gelu": Activation.GELU}[c["activation_function"]]
    spec = TransformerSpec.from_config((c["encoder_layers"], c["decoder_layers"]), c["encoder_attention_heads"], pre_norm=False, activation=how)

    def linear(s, k):
        s.weight, s.bias = w[k + ".weight"], w[k + ".bias"]

    def norm(s, k):
        s.gamma, s.beta = w[k + ".weight"], w[k + ".bias"]

    def attention(s, k, own):
        p = [LinearSpec() for _ in range(3)]
        for q, x in zip(p, "qkv"):
            linear(q, f"{k}.{x}_proj")
        for q, part in zip(s.linear, [p] if own else [p[:1], p[1:]]):
            fuse_linear(q, part)
        linear(s.linear[-1], k + ".out_proj")

    n, d = c["vocab_size"] - 1, c["d_model"]  # the last word is <pad>, which the original model does not have
    words = w["model.shared.weight" if "model.shared.weight" in w else "model.encoder.embed_tokens.weight"][:n]
    turn = np.arange(c["max_position_embeddings"])[:, None] / np.power(10000, 2 * np.arange(d // 2) / d)[None]
    for side, s in (("encoder", spec.encoder), ("decoder", spec.decoder)):
        s.scale_embeddings = math.sqrt(d) if c["scale_embedding"] else 1.0
        s.position_encodings.encodings = np.concatenate([np.sin(turn), np.cos(turn)], 1).astype(np.float32)
        (s.embeddings[0] if isinstance(s.embeddings, list) else s.embeddings).weight = words
        for i, layer in enumerate(s.layer):
            k = f"model.{side}.layers.{i}"
            attention(layer.self_attention, k + ".self_attn", True)
            norm(layer.self_attention.layer_norm, k + ".self_attn_layer_norm")
            if side == "decoder":
                attention(layer.attention, k + ".encoder_attn", False)
                norm(layer.attention.layer_norm, k + ".encoder_attn_layer_norm")
            linear(layer.ffn.linear_0, k + ".fc1")
            linear(layer.ffn.linear_1, k + ".fc2")
            norm(layer.ffn.layer_norm, k + ".final_layer_norm")
    spec.decoder.start_from_zero_embedding = True
    spec.decoder.projection.weight, spec.decoder.projection.bias = words, w["final_logits_bias"].reshape(-1)[:n]
    vocab = json.loads((src / "vocab.json").read_text("utf-8"))
    names = sorted(vocab, key=vocab.get)[:n]
    spec.register_source_vocabulary(names)
    spec.register_target_vocabulary(names)
    spec.config.eos_token = spec.config.decoder_start_token = "</s>"
    spec.config.unk_token = "<unk>"
    spec.validate()
    spec.optimize(quantization="int8")
    dst.mkdir(parents=True, exist_ok=True)
    spec.save(str(dst))
