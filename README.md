Biblioteca de Mulheres na Física

Acervo bibliográfico aberto dedicado à consulta e à valorização da produção científica de mulheres na Física. Os registros reúnem publicações em seis recortes geográficos iniciais: Brasil, Estados Unidos, Alemanha, Rússia/URSS, Índia e Japão.

Estado atual do acervo

• 9.631 obras únicas (sem duplicações entre coautoras da base);
• 478 pesquisadoras com ao menos uma publicação vinculada;
• Agrupamento de grandes colaborações científicas na mesma ficha de obra.

Funcionalidades

• Catálogo unificado: busca por título ou pesquisadora, com filtros por país, tipo de publicação (artigo, livro ou capitulo) e subárea da Física (incluindo Astrofísica, Matéria condensada, Ensino de Física, Física nuclear e de partículas e Óptica e física atômica/molecular);
• Acesso direto e citações: link direto via DOI, link de PDF aberto quando disponível e geração automática de referências em ABNT, APA e BibTeX;
• Perfis de pesquisadoras: mini-biografia, afiliação institucional, gráfico em linha do tempo das publicações por ano e vínculo com o Currículo Lattes (ou atalho de busca na Plataforma Lattes para pesquisadoras brasileiras sem identificador cadastrado no Wikidata).

Fontes de dados

• Wikidata: identificação inicial de pesquisadoras, descrições curtas e identificador do Currículo Lattes (propriedade P1007);
• OpenAlex: artigos, citações, classificação temática, afiliação institucional e links de acesso aberto;
• Open Library: busca complementar de livros.

Arquivos principais

• biblioteca_fisicas.py: coleta de dados nas APIs abertas e servidor web local em Flask;
• biblioteca_fisicas.db: banco SQLite com as tabelas autoras, obras e obra_autoras (relacionamento muitos-para-muitos para evitar repetição em coautorias).

Como executar localmente

Instale as dependências:
bash
{pip install flask requests}
Inicie o servidor local:
bash
{python biblioteca_fisicas.py servir}
Depois abra http://127.0.0.1:5000 no navegador. Para atualizar ou ampliar a coleta de um país específico:
bash
{python biblioteca_fisicas.py coletar Brasil}

Limitações e colaboração

Os metadados vêm de bases abertas e podem conter lacunas, homônimos, sobrenomes compostos separados automaticamente nas citações ou ausência de códigos Lattes. Sugestões de inclusão de pesquisadoras brasileiras, correção de subáreas e revisão de registros são bem-vindas por meio das Issues deste repositório.
