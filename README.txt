අද පුවත් - setup (විනාඩි 10ක වැඩක්)
1. github.com හි නව repository එකක් හදන්න (Public), මේ folder එකේ ඇති සියලු files upload කරන්න (.github folder එකත් ඇතුලුව).
2. Settings > Pages > Source = "GitHub Actions".
3. Actions tab > "Daily news digest" > Run workflow. පළමු වරට අතින් ධාවනය කරන්න.
4. එයින් පසු හැමදා හවස 5ට (ලංකා වේලාව) ස්වයංක්‍රීයව යාවත්කාලීන වේ.
5. Android Chrome එකෙන් ඔබේ Pages link එක (https://<username>.github.io/<repo>/) විවෘත කර, ⋮ > "Add to Home screen".
Feed එකක් වැඩ නොකරන්නේ නම් Actions log එකේ FAILED ලෙස පෙනේ; fetch_news.py හි FEEDS ලැයිස්තුව වෙනස් කරන්න.
