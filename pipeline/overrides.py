"""Hand corrections for famous records that OpenAlex gets wrong.

corpus.py applies these after the automatic repairs. They exist because the
most cited records are the most visible ones on the map, and a few dozen of
them are wrong in ways no rule can detect:

  * a textbook's citations attached to somebody's *review* of the textbook, so
    the record carries the reviewer's name and the review's journal;
  * one work split over several records (first edition, later edition, a
    reprint), each holding a share of the citations;
  * records that are not a work at all but have swallowed thousands of
    citations (a journal's name, a whole proceedings series).

Every entry was checked by hand against the top 2,500 computer-science records
of the 2026-10 snapshot. Keys are OpenAlex work ids (the number after "W").
Nothing here is needed for the pipeline to run; delete an entry and the record
simply appears as OpenAlex has it.
"""

# id -> fields to replace. `year` also resets the date to that year.
FIX = {
    2163605009: {"year": 2012, "venue": "Advances in Neural Information Processing Systems"},  # AlexNet (listed as the 2017 CACM reprint)
    3023540311: {"authors": ["David E. Goldberg"], "venue": "Addison-Wesley"},
    2140190241: {"authors": ["Jiawei Han", "Micheline Kamber", "Jian Pei"], "venue": "Morgan Kaufmann", "year": 2000},
    2148603752: {"authors": ["Vladimir N. Vapnik"], "venue": "Wiley", "year": 1998},
    4214717370: {"authors": ["Richard S. Sutton", "Andrew G. Barto"], "venue": "MIT Press", "year": 1998},
    2798333393: {"authors": ["John G. Proakis"], "venue": "McGraw-Hill"},
    3120740533: {"venue": "University of California, Irvine"},
    2084812512: {"venue": "University of California, Irvine"},
    1594031697: {"title": "Classification and Regression Trees",
                 "authors": ["Leo Breiman", "Jerome H. Friedman", "Richard A. Olshen", "Charles J. Stone"],
                 "venue": "Wadsworth", "year": 1984},
    2122410182: {"title": "Artificial Intelligence: A Modern Approach",
                 "authors": ["Stuart J. Russell", "Peter Norvig"], "venue": "Prentice Hall", "year": 1995},
    2799061466: {"authors": ["Richard O. Duda", "Peter E. Hart", "David G. Stork"], "venue": "Wiley", "year": 2000},
    4320013936: {"title": "Generative Adversarial Nets",
                 "authors": ["Ian J. Goodfellow", "Jean Pouget-Abadie", "Mehdi Mirza", "Bing Xu", "David Warde-Farley",
                             "Sherjil Ozair", "Aaron Courville", "Yoshua Bengio"],
                 "venue": "Advances in Neural Information Processing Systems", "year": 2014},
    1631356911: {"authors": ["Michael A. Nielsen", "Isaac L. Chuang"], "venue": "Cambridge University Press", "year": 2000},
    3145128584: {"authors": ["Thomas H. Cormen", "Charles E. Leiserson", "Ronald L. Rivest", "Clifford Stein"],
                 "venue": "MIT Press", "year": 1990},
    1667165204: {"title": "Probability, Random Variables, and Stochastic Processes",
                 "authors": ["Athanasios Papoulis"], "venue": "McGraw-Hill"},
    4248175462: {"year": 2008, "venue": "bitcoin.org"},  # Bitcoin white paper (listed as a 2019 SSRN upload)
    3029645440: {"title": "Numerical Optimization", "authors": ["Jorge Nocedal", "Stephen J. Wright"], "venue": "Springer", "year": 1999},
    1576818901: {"venue": "MIT Press"},
    2798766386: {"authors": ["Dimitri P. Bertsekas"], "venue": "Athena Scientific"},
    1965392255: {"authors": ["Steven M. Kay"], "venue": "Prentice Hall", "year": 1993},
    2038721957: {"title": "WordNet: An Electronic Lexical Database", "authors": ["Christiane Fellbaum"],
                 "venue": "MIT Press", "year": 1998},
    3146166473: {"title": "Time Series Analysis", "authors": ["James D. Hamilton"], "venue": "Princeton University Press", "year": 1994},
    2135346934: {"authors": ["Keinosuke Fukunaga"], "venue": "Academic Press"},
    2002089154: {"authors": ["John E. Hopcroft", "Jeffrey D. Ullman"], "venue": "Addison-Wesley", "year": 1979},
    2999729612: {"authors": ["Leonard Kaufman", "Peter J. Rousseeuw"], "venue": "Wiley", "year": 1990},
    1660562555: {"authors": ["Alfred J. Menezes", "Paul C. van Oorschot", "Scott A. Vanstone"], "venue": "CRC Press", "year": 1996},
    1554663460: {"venue": "Oxford University Press", "year": 1995},
    1532325895: {"authors": ["Christopher D. Manning", "Prabhakar Raghavan", "Hinrich Schütze"],
                 "venue": "Cambridge University Press", "year": 2008},
    2150593711: {"authors": ["Stuart P. Lloyd"]},
    2113638573: {"authors": ["Ralph O. Schmidt"]},
    2152195021: {"year": 1995},  # particle swarm optimization (ICNN 1995; listed by its 2002 online date)
    2109364787: {"year": 1995},
    2106335692: {"year": 2000},  # LEACH (HICSS 2000)
    2164598857: {"year": 2001},  # Viola-Jones (CVPR 2001)
    2099111195: {"year": 1991},  # Elements of Information Theory, first edition
    1497256448: {"year": 1975},  # Adaptation in Natural and Artificial Systems, first edition
    2173213060: {"year": 2004},  # MapReduce (OSDI 2004)
    # ---- books whose record is a review or an anonymous catalogue entry ------
    3140968660: {"authors": ["David J. C. MacKay"], "venue": "Cambridge University Press", "year": 2003},
    2158685692: {"authors": ["Ben Shneiderman"], "venue": "Addison-Wesley", "year": 1987},
    4291236916: {"authors": ["David G. Luenberger"], "venue": "Addison-Wesley", "year": 1984},
    4307347247: {"authors": ["Dimitri P. Bertsekas", "John N. Tsitsiklis"], "venue": "Athena Scientific", "year": 1996},
    1490482062: {"authors": ["James D. Foley", "Andries van Dam", "Steven K. Feiner", "John F. Hughes"],
                 "venue": "Addison-Wesley", "year": 1990},
    2129813073: {"authors": ["Marc Prensky"], "venue": "On the Horizon", "year": 2001},
    2070825935: {"authors": ["Donna J. Haraway"], "venue": "Routledge", "year": 1991},
    1569685525: {"authors": ["Robert H. Perry", "Don W. Green"], "venue": "McGraw-Hill"},
    2155843307: {"authors": ["Edward R. Tufte"], "venue": "Graphics Press", "year": 1983},
    2300567117: {"authors": ["Henry Jenkins"], "venue": "NYU Press", "year": 2006},
    2143891888: {"year": 2000},  # Pearl, Causality, first edition
    1977545325: {"authors": ["Ravindra K. Ahuja", "Thomas L. Magnanti", "James B. Orlin"], "venue": "Prentice Hall", "year": 1993},
    2004603793: {"authors": ["Donald A. Norman"], "venue": "Basic Books", "year": 1988},
    1555915743: {"venue": "Morgan Kaufmann", "year": 1990},  # Hennessy & Patterson
    1936022305: {"authors": ["Roger S. Pressman"], "venue": "McGraw-Hill", "year": 1982},
    2033819227: {"year": 2000},  # Hartley & Zisserman, first edition
    2164741953: {"authors": ["Jean Serra"], "venue": "Academic Press"},
    2123838014: {"authors": ["Solomon Kullback"], "venue": "Wiley"},
    1534416612: {"authors": ["David G. Luenberger"], "venue": "Wiley", "year": 1969},
    2787523326: {"authors": ["Mokhtar S. Bazaraa", "Hanif D. Sherali", "C. M. Shetty"], "venue": "Wiley"},
    2163284576: {"authors": ["Geoffrey C. Bowker", "Susan Leigh Star"], "venue": "MIT Press", "year": 1999},
    2118587067: {"authors": ["Michael R. Anderberg"], "venue": "Academic Press"},
    1841352775: {"authors": ["Byron Reeves", "Clifford Nass"], "venue": "Cambridge University Press", "year": 1996},
    2009543464: {"authors": ["David J. Sheskin"], "venue": "Chapman & Hall/CRC"},
    1622620102: {"authors": ["Azriel Rosenfeld", "Avinash C. Kak"], "venue": "Academic Press"},
    2137865376: {"authors": ["Robin Milner"], "venue": "Springer"},
    2088563966: {"authors": ["Allen Newell"], "venue": "Harvard University Press", "year": 1990},
    2254117219: {"authors": ["Jay David Bolter", "Richard Grusin"], "venue": "MIT Press"},
    1669104078: {"authors": ["Dimitri P. Bertsekas"], "venue": "Academic Press"},
    1536929369: {"authors": ["Michael A. Arbib"], "venue": "MIT Press", "year": 1995},
    1565212980: {"authors": ["Manfredo P. do Carmo"], "venue": "Prentice-Hall", "year": 1976},
    1994188141: {"authors": ["James L. Peterson"], "venue": "Prentice Hall", "year": 1981},
    2138709157: {"authors": ["C. J. Date"], "venue": "Addison-Wesley"},
    2103983685: {"authors": ["Muhammad Iqbal"], "venue": "Academic Press"},
    1559536185: {"authors": ["Peter S. Maybeck"], "venue": "Academic Press"},
    1623080549: {"authors": ["Julius T. Tou", "Rafael C. Gonzalez"], "venue": "Addison-Wesley", "year": 1974},
    1570082825: {"authors": ["George J. Klir", "Tina A. Folger"], "venue": "Prentice Hall", "year": 1988},
    1833785989: {"authors": ["Gerard Salton"], "venue": "Addison-Wesley"},
    1586442777: {"authors": ["Donald A. Norman"], "venue": "Basic Books"},
    2028310195: {"authors": ["Olivier Faugeras"], "venue": "MIT Press", "year": 1993},
    2080523684: {"authors": ["Jochen Hoefs"], "venue": "Springer"},
    2409433878: {"authors": ["IEEE Computer Society"], "venue": "IEEE Std 802.11", "year": 1997},
    2117362154: {"authors": ["Bernie Trilling", "Charles Fadel"], "venue": "Jossey-Bass", "year": 2009},
    4212848460: {"authors": ["Usama M. Fayyad", "Gregory Piatetsky-Shapiro", "Padhraic Smyth", "Ramasamy Uthurusamy"],
                 "venue": "AAAI Press / MIT Press", "year": 1996},
    2001598892: {"authors": ["Bernard P. Zeigler"], "venue": "Academic Press"},
    4213348475: {"authors": ["Walter A. Rosenblith"], "venue": "MIT Press"},
    1510543252: {"authors": ["William Gropp", "Ewing Lusk", "Anthony Skjellum"], "venue": "MIT Press", "year": 1994},
    2069501481: {"authors": ["Lawrence R. Rabiner", "Ronald W. Schafer"], "venue": "Prentice-Hall", "year": 1978},
    2162621793: {"authors": ["Jeffrey D. Ullman"], "venue": "Computer Science Press", "year": 1988},
    2297172695: {"authors": ["Ronald C. Arkin"], "venue": "MIT Press", "year": 1998},
    4242721106: {"authors": ["Andy Field", "Jeremy Miles", "Zoë Field"], "venue": "Sage"},
    2110293626: {"authors": ["Edward H. Shortliffe"], "venue": "Elsevier"},
    658559791: {"authors": ["G. W. Stewart", "Ji-guang Sun"], "venue": "Academic Press", "year": 1990},
    4206028667: {"authors": ["Carl W. Helstrom"], "venue": "Academic Press"},
    2983995785: {"authors": ["Frederick P. Brooks Jr."], "venue": "Addison-Wesley", "year": 1975},
    2129183345: {"authors": ["Giovanni De Micheli"], "venue": "McGraw-Hill"},
    1501162218: {"authors": ["Bart Kosko"], "venue": "Prentice-Hall"},
    2105505307: {"authors": ["Herbert B. Enderton"], "venue": "Academic Press", "year": 1972},
    1547714734: {"authors": ["T. W. Ridler", "S. Calvard"]},
    1510316655: {"authors": ["Eric S. Raymond"], "venue": "O'Reilly", "year": 1999},
    1484387568: {"authors": ["Roland Siegwart", "Illah R. Nourbakhsh", "Davide Scaramuzza"], "venue": "MIT Press", "year": 2004},
    1603631609: {"authors": ["Dan Simon"], "venue": "Wiley", "year": 2006},
    2168353136: {"authors": ["E. Oran Brigham"], "venue": "Prentice Hall", "year": 1988},
    3022909171: {"authors": ["Nicholas J. Higham"], "venue": "SIAM"},
    1651701101: {"authors": ["Martin Helander"], "venue": "North-Holland"},
    2060924166: {"authors": ["Götz Alefeld", "Jürgen Herzberger"], "venue": "Academic Press"},
    # ---- books filed as "reviewer, author" in the journal that reviewed them ----
    1971784203: {"authors": ["Anil K. Jain", "Richard C. Dubes"], "venue": "Prentice Hall", "year": 1988},
    2041905826: {"authors": ["Claude E. Shannon", "Warren Weaver"], "venue": "University of Illinois Press", "year": 1949},
    2936069350: {"authors": ["Robert E. Stake"], "venue": "Sage", "year": 1995},
    1963547452: {"authors": ["Alexander Schrijver"], "venue": "Wiley", "year": 1986},
    2325227998: {"authors": ["Gerard Salton", "Michael J. McGill"], "venue": "McGraw-Hill", "year": 1983},
    1968143987: {"authors": ["George L. Nemhauser", "Laurence A. Wolsey"], "venue": "Wiley", "year": 1988},
    2322524800: {"authors": ["Sheldon M. Ross"], "venue": "Academic Press"},
    1971947347: {"authors": ["Josef Stoer", "Roland Bulirsch"], "venue": "Springer", "year": 1980},
    2117853077: {"authors": ["Geoffrey J. McLachlan", "Thriyambakam Krishnan"], "venue": "Wiley", "year": 1997},
    2108704847: {"authors": ["John von Neumann", "Arthur W. Burks"], "venue": "University of Illinois Press", "year": 1966},
    3022136271: {"authors": ["James H. Wilkinson"], "venue": "Oxford University Press", "year": 1965},
    1485768391: {"authors": ["Peter J. Brockwell", "Richard A. Davis"], "venue": "Springer", "year": 1987},
    2163899311: {"authors": ["M. B. Priestley"], "venue": "Academic Press", "year": 1981},
    2146766088: {"authors": ["Grace Wahba"], "venue": "SIAM", "year": 1990},
    1983771474: {"authors": ["Andrew C. Harvey"], "venue": "Cambridge University Press", "year": 1989},
    2751752: {"authors": ["Patrick H. Winston"], "venue": "McGraw-Hill", "year": 1975},
    1892502720: {"authors": ["Sherry Turkle"], "venue": "Basic Books"},
    2032152873: {"authors": ["Philip N. Johnson-Laird"], "venue": "Harvard University Press", "year": 1983},
    2569133694: {"authors": ["Richard S. Varga"], "venue": "Prentice-Hall", "year": 1962},
    2049287603: {"authors": ["Wayne A. Fuller"], "venue": "Wiley", "year": 1976},
    2005314985: {"title": "Computational Geometry: An Introduction", "authors": ["Franco P. Preparata", "Michael Ian Shamos"],
                 "venue": "Springer", "year": 1985},
    4247537352: {"authors": ["Rafael C. Gonzalez", "Paul Wintz"], "venue": "Addison-Wesley", "year": 1977},
    2595897327: {"authors": ["Walter Rudin"], "venue": "McGraw-Hill"},
    1981663184: {"authors": ["Donald E. Knuth"], "venue": "Addison-Wesley", "year": 1969},
    1486594980: {"authors": ["Chris Chatfield"], "venue": "Chapman & Hall"},
    1995494078: {"authors": ["Simon N. Wood"], "venue": "Chapman & Hall/CRC", "year": 2006},
    3012317737: {"authors": ["Roger Fletcher"], "venue": "Wiley", "year": 1987},
    2044535354: {"authors": ["Michèle Basseville", "Igor V. Nikiforov"], "venue": "Prentice-Hall", "year": 1993},
    2530006810: {"authors": ["Hartley Rogers"], "venue": "McGraw-Hill", "year": 1967},
    2329937548: {"title": "Plans and the Structure of Behavior",
                 "authors": ["George A. Miller", "Eugene Galanter", "Karl H. Pribram"], "venue": "Holt"},
    2568392743: {"authors": ["S. Lawrence Marple"], "venue": "Prentice-Hall", "year": 1987},
    2038166203: {"authors": ["Elliott D. Kaplan"], "venue": "Artech House", "year": 1996},
    1995990042: {"authors": ["John H. Conway", "Neil J. A. Sloane"], "venue": "Springer", "year": 1988},
    2028145673: {"authors": ["Ronald A. Howard"], "venue": "MIT Press", "year": 1960},
    2284281974: {"authors": ["L. S. Pontryagin", "V. G. Boltyanskii", "R. V. Gamkrelidze", "E. F. Mishchenko"],
                 "venue": "Wiley", "year": 1962},
    3003414507: {"authors": ["Asher Peres"], "venue": "Kluwer", "year": 1993},
    2118217749: {"title": "JPEG2000: Image Compression Fundamentals, Standards and Practice",
                 "authors": ["David S. Taubman", "Michael W. Marcellin"], "venue": "Kluwer"},
    4251323503: {"authors": ["J. A. Bondy", "U. S. R. Murty"], "venue": "Macmillan", "year": 1976},
    4292864963: {"authors": ["Kaisa Miettinen"], "venue": "Kluwer", "year": 1999},
    2098301339: {"authors": ["David R. Brillinger"], "venue": "Holt, Rinehart and Winston", "year": 1975},
    2152530926: {"authors": ["Donald Gross", "Carl M. Harris"], "venue": "Wiley", "year": 1974},
    4292713895: {"authors": ["Walter Enders"], "venue": "Wiley"},
    2166698530: {"authors": ["D. M. Titterington", "A. F. M. Smith", "U. E. Makov"], "venue": "Wiley", "year": 1985},
    2724503895: {"authors": ["N. I. Muskhelishvili"], "venue": "Noordhoff", "year": 1953},
    2610881169: {"authors": ["Edward R. Tufte"], "venue": "Graphics Press", "year": 1990},
    1970655212: {"authors": ["Vic Barnett", "Toby Lewis"], "venue": "Wiley", "year": 1978},
    2163288162: {"authors": ["David W. Scott"], "venue": "Wiley", "year": 1992},
    2095296829: {"authors": ["Lawrence R. Rabiner", "Bernard Gold"], "venue": "Prentice-Hall"},
    2064759901: {"authors": ["W. Wesley Peterson"], "venue": "MIT Press", "year": 1961},
    2129476886: {"authors": ["Geoffrey J. McLachlan"], "venue": "Wiley", "year": 1992},
    2025297205: {"authors": ["Hans Reichenbach"], "venue": "Macmillan", "year": 1947},
    2012140001: {"authors": ["Marvin L. Minsky"], "venue": "Prentice-Hall", "year": 1967},
    2029027380: {"authors": ["Monson H. Hayes"], "venue": "Wiley", "year": 1996},
    2147243899: {"authors": ["C. Radhakrishna Rao", "Sujit Kumar Mitra"], "venue": "Wiley", "year": 1971},
    2142334564: {"authors": ["Donald Michie", "David J. Spiegelhalter", "Charles C. Taylor"], "venue": "Ellis Horwood", "year": 1994},
    2322002063: {"authors": ["Frank Rosenblatt"], "venue": "Spartan Books", "year": 1962},
    2049742719: {"authors": ["William Feller"], "venue": "Wiley"},
    2126231666: {"authors": ["William W. S. Wei"], "venue": "Addison-Wesley", "year": 1990},
    2090937473: {"authors": ["Bruno Latour"], "venue": "Harvard University Press", "year": 1996},
    2103917930: {"authors": ["Joshua Meyrowitz"], "venue": "Oxford University Press", "year": 1985},
    2167826316: {"authors": ["Joe Whittaker"], "venue": "Wiley", "year": 1990},
    # ---- works filed under a journal they never appeared in -------------------
    2101700394: {"venue": "ITU-T VCEG-M33"},
    3145042860: {"venue": "RFC 1321"},
    1487060125: {"venue": "W3C Recommendation"},
    2998023265: {"venue": "Cambridge University Press"},
    82072587: {"venue": "Prentice Hall"},
    1564534945: {"venue": "MIT Press"},
    1492640216: {"venue": "PhD thesis, Politecnico di Milano"},
    2127218421: {"venue": "Berkeley Symposium on Mathematical Statistics and Probability"},   # MacQueen, k-means
    1595498733: {"venue": "Wiley"},                                                          # Deb
    1680392829: {"venue": "International Joint Conference on Artificial Intelligence (IJCAI)"},  # Kohavi
    3017143921: {"venue": "Wiley"},                                                          # Duda & Hart
    # ---- the same, on the engineering maps ------------------------------------
    2744008313: {"authors": ["Suhas V. Patankar"], "venue": "Hemisphere", "year": 1980},
    1538006934: {"authors": ["Merrill I. Skolnik"], "venue": "McGraw-Hill", "year": 1962},
    105751747: {"authors": ["Graham C. Goodwin", "Kwai Sang Sin"], "venue": "Prentice-Hall", "year": 1984},
    2911726764: {"authors": ["Ven Te Chow"], "venue": "McGraw-Hill", "year": 1959},
    1490066004: {"title": "Soil Mechanics in Engineering Practice", "authors": ["Karl Terzaghi", "Ralph B. Peck"],
                 "venue": "Wiley", "year": 1948},
    2162123284: {"authors": ["Edward D. Palik"], "venue": "Academic Press"},
    1974293275: {"authors": ["Robert C. Reid", "John M. Prausnitz", "Bruce E. Poling"], "venue": "McGraw-Hill"},
    1559393815: {"venue": "Wiley"},
    2076978869: {"authors": ["James Clerk Maxwell"], "venue": "Dover (reprint of the 1873 treatise)"},
    227143473: {"authors": ["Masao Doi", "Sam F. Edwards"], "venue": "Oxford University Press", "year": 1986},
    1989157562: {"authors": ["Allen J. Bard", "Larry R. Faulkner"], "venue": "Wiley"},
    1983647929: {"authors": ["Warren L. Stutzman", "Gary A. Thiele"], "venue": "Wiley", "year": 1981},
    1549749298: {"authors": ["John D. Anderson"], "venue": "McGraw-Hill"},
    237963863: {"authors": ["H. C. van de Hulst"], "venue": "Wiley"},
    1566179750: {"authors": ["Daniel P. Raymer"], "venue": "AIAA"},
    1521560745: {"authors": ["James R. Wertz", "Wiley J. Larson"], "venue": "Kluwer / Microcosm"},
    2047492005: {"authors": ["L. J. Chu"]},
    226196830: {"authors": ["Y. C. Fung"], "venue": "Prentice-Hall", "year": 1965},
    1650765400: {"authors": ["Gerald J. Bierman"], "venue": "Academic Press"},
    4205279868: {"authors": ["Robert J. Mailloux"], "venue": "Artech House", "year": 1994},
    65255600: {"authors": ["Jian Li", "Petre Stoica"], "venue": "Wiley"},
    2145007605: {"authors": ["George P. Sutton"], "venue": "Wiley"},
    4205866191: {"authors": ["Nader Engheta", "Richard W. Ziolkowski"], "venue": "Wiley"},
    4246301727: {"authors": ["J. F. Manwell", "J. G. McGowan", "A. L. Rogers"], "venue": "Wiley"},
    1989584633: {"authors": ["Martin Reiser"], "venue": "Wiley", "year": 1994},
    4298563212: {"authors": ["Peter S. Maybeck"], "venue": "Academic Press"},
    2475771804: {"authors": ["Mark A. Richards", "James A. Scheer", "William A. Holm"], "venue": "SciTech"},
    4239377123: {"authors": ["H. F. W. Taylor"], "venue": "Thomas Telford"},
    2096885477: {"authors": ["Steven L. Kramer"], "venue": "Prentice Hall", "year": 1996},
    4253210064: {"authors": ["Arnold Klute"], "venue": "American Society of Agronomy"},
    1599869189: {"authors": ["Daniel Hillel"], "venue": "Academic Press", "year": 1998},
    1587662141: {"authors": ["H. G. Poulos", "E. H. Davis"], "venue": "Wiley", "year": 1980},
    1538416536: {"authors": ["Peter C. Hewlett"], "venue": "Elsevier"},
    1517115540: {"authors": ["Edward J. Haug", "Kyung K. Choi", "Vadim Komkov"], "venue": "Academic Press"},
    2156053130: {"authors": ["Daniel Hillel"], "venue": "Academic Press"},
    2313278888: {"authors": ["Arthur Erdélyi", "Wilhelm Magnus", "Fritz Oberhettinger", "Francesco G. Tricomi"],
                 "venue": "McGraw-Hill", "year": 1953},
    2058430348: {"authors": ["L. R. G. Treloar"], "venue": "Oxford University Press"},
    3145733612: {"authors": ["Lord Rayleigh"], "venue": "Dover (reprint of the 1877 treatise)"},
    2105583547: {"authors": ["Susan Standring"], "venue": "Elsevier"},
    2034579881: {"authors": ["Jacquelin Perry"], "venue": "SLACK"},
    2726542089: {"authors": ["D. Briggs", "M. P. Seah"], "venue": "Wiley"},
    1536945048: {"authors": ["Phillip E. Allen", "Douglas R. Holberg"], "venue": "Oxford University Press"},
    3008609509: {"authors": ["I. S. Gradshteyn", "I. M. Ryzhik"], "venue": "Academic Press"},
    585924654: {"authors": ["Friedrich Kremer", "Andreas Schönhals"], "venue": "Springer"},
    2490765418: {"authors": ["Simon M. Sze"], "venue": "Wiley", "year": 1969},
    # arXiv records whose title in the snapshot belongs to some later, unrelated upload
    4296932880: {"title": "Toy Models of Superposition"},
    4316135772: {"title": "Progress measures for grokking via mechanistic interpretability"},
}

# Open copies checked against authors, proceedings or university archives.
# The snapshot can point to a reprint, a retired gateway or an unrelated work.
OPEN_COPIES = {
    2194775991: "https://arxiv.org/pdf/1512.03385",  # Deep Residual Learning
    1995875735: "https://web.mit.edu/6.441/spring05/reading/shannon1948.pdf",  # A Mathematical Theory of Communication
    2163605009: "https://papers.nips.cc/paper_files/paper/2012/file/c399862d3b9d6b76c8436e924a68c45b-Paper.pdf",  # AlexNet
    2064675550: "https://people.idsia.ch/~juergen/lstm1997-2024head.pdf",  # Long Short-Term Memory
    2029667189: "https://www.ks.uiuc.edu/Publications/Papers/PDF/HUMP96/HUMP96.pdf",  # Visual Molecular Dynamics
    2108598243: "https://vision.stanford.edu/documents/ImageNet_CVPR2009.pdf",  # ImageNet
    2133665775: "https://ece.uwaterloo.ca/~z70wang/publications/ssim.pdf",  # Structural similarity
    2296319761: "https://web.stanford.edu/~boyd/cvxbook/bv_cvxbook.pdf",  # Convex Optimization
    2151103935: "https://www.cs.ubc.ca/~lowe/papers/ijcv04.pdf",  # Scale-Invariant Keypoints
    2295598076: "https://arxiv.org/pdf/1603.02754",  # XGBoost
    2049633694: "https://web.mit.edu/6.435/www/Dempster77.pdf",  # EM algorithm
    4320013936: "https://papers.nips.cc/paper_files/paper/2014/file/f033ed80deb0234979a61f95710dbe25-Paper.pdf",  # GAN
    2095705004: "https://www.jmlr.org/papers/volume15/srivastava14a/srivastava14a.pdf",  # Dropout
    2056760934: "https://users.wfu.edu/natalie/s12phy341/lecturenote/metropolis-et-al-1953-1.pdf",  # Metropolis et al.
    2162604832: "https://www.ars.usda.gov/ARSUserFiles/20360500/pdf_pubs/P0682.pdf",  # van Genuchten
    # These records otherwise point to the home page of a conference or journal.
    4412278314: "https://peteringwersen.info/publications/3640_tbas2012peterpeilingr.pdf",
    2019225144: "https://ora.ox.ac.uk/objects/uuid%3A01071c87-a9c4-4673-a649-bd8090c88d7f/files/m26dffbd1d61ebc203e1b0853e94b28d9",
    2632361607: "https://backend.orbit.dtu.dk/ws/files/7711354/ris_r_1441.pdf",
}

# record -> the record it is really part of (its citations move over)
MERGE = {
    1639032689: 3023540311,   # Goldberg, Genetic Algorithms in Search... (two records of one book)
    2121863487: 4214717370,   # Sutton & Barto, later record
    3085162807: 1594031697,   # CART: a second review
    2623293810: 2122410182,   # AIMA: Nilsson's review
    1663973292: 4212863985,   # "Book Review: Pattern Recognition and Machine Learning" -> Bishop's book
    2099471712: 4320013936,   # GAN: a Japanese-language record holding 19k of its citations
    3096831136: 4320013936,   # GAN: the 2020 CACM reprint
    2764347725: 1631356911,   # Nielsen & Chuang: a review
    2990961515: 1631356911,   # Nielsen & Chuang: 10th anniversary edition
    2752885492: 3145128584,   # CLRS: a review
    4211068006: 4248175462,   # Bitcoin: a second SSRN record
    4254687493: 1587026990,   # ggplot2, second edition
    4242289937: 1587026990,   # ggplot2: a chapter record
    1810028515: 1587026990,   # ggplot2: a review
    2912565176: 4211007335,   # Zadeh, Fuzzy sets: a 1996 reprint
    # ---- reviews and anonymous copies the automatic rule cannot pair up -------
    4239720002: 2342091124,   # Nielsen, Usability Engineering
    4250143236: 2159080219,   # Pearl, Probabilistic Reasoning in Intelligent Systems
    4302339081: 2002089154,   # Hopcroft & Ullman
    87496662: 1492221128, 1999542175: 1492221128, 2038085771: 1492221128,       # Haykin, Adaptive Filter Theory
    2054804336: 3017143921, 2084134149: 3017143921, 2800394774: 3017143921, 3016210511: 3017143921,  # Duda & Hart 1973
    1607198972: 3140968660, 2165363188: 3140968660,                             # MacKay
    2995575468: 2158685692, 2131664240: 2158685692, 2326713822: 2158685692, 262436420: 2158685692,   # Shneiderman
    2266946488: 4291236916,                                                     # Luenberger
    1576452626: 4307347247, 4205326910: 4307347247,                             # Neuro-Dynamic Programming
    1544449924: 1490482062,                                                     # Foley et al.
    4300975645: 2070825935, 4300801895: 2070825935, 4240322660: 2070825935,     # Haraway
    4299940692: 1569685525, 2798469783: 1569685525, 2780214753: 1569685525,     # Perry's handbook
    4299298909: 2155843307, 2327525319: 2155843307, 2106814120: 2155843307,
    2618814260: 2155843307, 2610685016: 2155843307, 4372229493: 2155843307,     # Tufte
    2119567691: 2334782222,                                                     # Puterman
    3133236490: 2143891888, 4299515571: 2143891888, 284239745: 2143891888,      # Pearl, Causality
    2044503966: 3146166473,                                                     # Hamilton
    2316478175: 1554663460,                                                     # Bishop, Neural Networks for Pattern Recognition
    2209124607: 2033819227, 1976595761: 2033819227,                             # Hartley & Zisserman
    1982686915: 1647572132,                                                     # Balanis, Antenna Theory
    4214777302: 1974293275,                                                     # The Properties of Gases and Liquids
    2039469634: 1989157562,                                                     # Bard & Faulkner
    2038821639: 1647572132,                                                     # Balanis: another review
    2330205673: 2145007605,                                                     # Sutton, Rocket Propulsion Elements
    4296421648: 1490066004,                                                     # Terzaghi & Peck
    3113221786: 3008609509,                                                     # Gradshteyn & Ryzhik, a later edition
    2046245205: 1667165204,                                                     # Papoulis: Proakis's review
    2031766713: 2490765418,                                                     # Sze: a review
    3147289055: 2490765418,                                                     # Sze: 14k citations filed under a 2002 book of the same title
    4206180546: 1965392255,                                                     # Kay, Statistical Signal Processing
    1554944419: 1480376833,                                                     # The Elements of Statistical Learning, with its subtitle
    4205687621: 2799061466,                                                     # Duda, Hart & Stork under two strangers' names
    2904250082: 3023540311, 2152150600: 3023540311,                             # Goldberg, Genetic Algorithms
    2330820318: 1594031697,                                                     # CART: a third review
    3120421331: 2153635508,                                                     # LIBSVM
    2135732933: 4248107770,                                                     # Lipinski et al.: the 2001 reprint of the 1997 paper
    1971530845: 2300567117,                                                     # Jenkins, Convergence Culture
    4301808069: 1963547452,                                                     # Schrijver
    4230982142: 2164741953,                                                     # Serra
    2942228371: 1667165204,                                                     # Papoulis
    2051220667: 1501162218,                                                     # Kosko
    2970515629: 1587026990,                                                     # ggplot2: a review of the second edition
    2331052961: 1970655212,                                                     # Barnett & Lewis
}

# not works: names of journals and series that collected stray citations, and
# records whose citations plainly belong to something else we cannot identify
DROP = {
    1517701247,   # "Harvard Business Review"
    4381304672,   # an LNCS chapter carrying the series' citations
    4235187224,   # "From dissertation abstracts international"
    2738453812,   # a museum specimen data set
    2008854521,   # a 2014 medical paper "cited" since 1970
    1676314349,   # "IEEE Transactions on Pattern Analysis and Machine Intelligence"
    2516321972,   # "Transportation Research Record"
    2256883185,   # "NTIS (National Technical Information Service)"
    4233250638,   # "European Committee for Standardization"
    4214671568,   # "Soviet Physics—Doklady"
}
