# Validação ampliada de opções — 29/11/2026

As correções e testes desta rodada já foram publicados no
[commit `98898cd`](https://github.com/BipoXDXD/hi3d-studio-mcp/commit/98898cdbb8c01f9e0556f2f61712f54a0a0e41bf).
A [revalidação independente](revalidation-2026-11-29.md) confirma novamente as
suítes existentes e registra a verificação do código instalado e do CI.

Esta rodada complementa a [matriz das 60 ferramentas](validation-2026-11-29.md). Exercita modos, formatos e presets que não estavam cobertos pela primeira operação de cada ferramenta. As chamadas de produção usam o MCP Hi3D Studio; testes de regressão usam o mesmo registro e Blender real em sessão temporária. Não é o produto cartesiano de todos os parâmetros, nem certificação de impressão física.

Ambiente: macOS, Blender 5.3.0, Python 3.14. Nenhum aplicativo, pacote Python, extensão ou modelo foi instalado nesta rodada. Rigify e o ambiente neural já estavam disponíveis.

## Seis correções encontradas pelas operações reais

1. Exportar `.blend` com `objects=[...]` incluía objetos vizinhos. A exportação agora escreve uma cena separada, inclui armature/pais necessários e preserva a cena ativa.
2. `split_model(mode="loose")` descartava componentes pequenos pelo filtro padrão e ignorava `export_dir`. Agora mantém todos os componentes e exporta cada parte solicitada.
3. `split_model(mode="material")` incluía malhas não selecionadas no resultado/exportação. Agora limita o resultado aos objetos processados.
4. `blender_load(weld="never")` ainda soldava vértices porque a string era avaliada como verdadeira. Agora respeita o valor. `merge_vertices` continua sendo uma opção separada do importador glTF.
5. `blender_load(clear=False)` substituía a cena ao abrir `.blend`. Agora acrescenta os objetos do arquivo e preserva os existentes.

6. `blender_repair` corrigia a geometria, mas retornava limites espaciais desatualizados. Agora atualiza o dependency graph antes das estatísticas finais. Uma fixture passou de quatro arestas abertas para zero, de 120 mm para 40 mm nos eixos Y/Z e manteve o vizinho intacto.

## Modos locais exercitados

| Área | Operação real e evidência |
|---|---|
| Retopologia | Quad com symmetry/preserve_sharp/auto_prepare; alvo 600, resultado 617 faces; rebake diffuse 128² incorporado no GLB. Voxel já validado antes. Contagem alvo não é garantia exata. |
| Bases | Circle anterior; beveled_circle, square e hex agora, união booleana e texto 3D. |
| Cortes | Planos inclinados; none/dovetail/ball/magnet; pin anterior. Exportação STL e preview de três partes. Loose/material com duas partes e vizinho preservado após correção. A geometria não certifica tolerâncias físicas. |
| Maker presets | Fridge magnet, keychain, miniatura 75 mm e display figurine; miniatura 32 mm anterior. |
| Importação/exportação | GLB, glTF, OBJ, STL, FBX, USDZ, PLY, 3MF e BLEND; GLB Draco; reimportação real. BLEND selecionado e cena inteira, append sem limpeza, weld auto/never/always. |
| Conversão | Saídas glTF/OBJ/FBX/USDZ/PLY/3MF/BLEND agora; GLB/STL já exercitados. |
| LOD | glTF, FBX, OBJ e USDZ, além de GLB anterior. |
| Rig | Rigify local: 222 ossos, 35 deformadores, 516/516 vértices ponderados. Personagem gerado real: redução de 2 milhões para 20 mil faces, 21 ossos e 9.916/9.916 vértices ponderados; BLEND reimportado com modificador armature preservado. Pesos completos não garantem deformação artística perfeita. |
| Poses | Rest, hero, contrapposto, action, walk_step, T-pose, A-pose; wave anterior. Rotação explícita de Head, bake da pose e remoção da armature também exercitados. |
| Exportação de personagem | GLB, glTF, FBX, USDZ e BLEND; GLB com skin e versão com pose aplicada sem skin. Compatibilidade com engines externas não foi testada. |
| Render | Material/textured, clay, wire e overhangs; vistas frontal/traseira/laterais/superior/inferior/isométricas; transparência; Metal GPU e CPU. |
| Turntable | GIF e sequência PNG de seis frames; MP4 anterior. |
| Escultura/transformações | Smooth/sharpen/inflate/deflate e laplacian anterior; espelhamento XYZ, conversões Y-up/Z-up, origens center/keep/bottom, escala por eixo, decimate planar/collapse. |
| Booleanas | Union/EXACT, intersect/MANIFOLD, difference/FLOAT. Não todas as combinações de solver e malha. |
| Multicolor | Paleta explícita de três cores, suavização e exportação GLB/OBJ/FBX/3MF; modos single e by_material em rodadas combinadas. |
| Partes soltas | All, largest e top_n; vizinho mantido fora da filtragem/exportação. |
| Relevo | Luminance e neural já existente; emboss/engrave; invert/rmbg; rect/square/circle/oval; STL/GLB/3MF/OBJ/PNG/EXR/PLY. |
| Bordado | Densidades low/high, além de medium anterior; DST e preview. Máquina física não testada. |
| Sessão | Save/reset/open e restauração da sessão original. Fixtures temporárias; nenhum backup da cena do usuário. |


## Operações pagas concluídas e baixadas

Quinze tarefas aceitas, todas concluídas. Consultas e downloads exigiram resultado ao vivo (`allow_cached=false`). Custo conjunto observado: **310 créditos da assinatura**, sem Open API. Não houve repetição automática de submissão. As duas rejeições de estilo não geraram tarefa nem débito observado.

| Opção | Créditos | Resultado conferido |
|---|---:|---|
| v3.0 Master, somente geometria | 130 | GLB de 4.984.554 triângulos; importação real no Blender |
| v2.1 Fast | 10 | GLB de 1.999.292 triângulos |
| v2.1 High Quality | 30 | GLB de 1.998.656 triângulos |
| v2.0 Balanced | 20 | GLB de 1.999.880 triângulos |
| v2.0 High Quality | 30 | GLB de 1.999.670 triângulos |
| Nano-Banana-Pro multiview | 10 | Quatro imagens distintas, 502×502 cada |
| GPT Image 2, 16:9 solicitado | 10 | Imagem de 1088×608; proporção aproximada retornada pelo serviço |
| GPT Image 2.5, 9:16 solicitado | 10 | Imagem de 608×1088; proporção aproximada retornada pelo serviço |
| Seedream v5.5, 4:3 | 3 | Imagem de 2048×1536 |
| Seedream v5.5, 3:4 | 3 | Imagem de 1536×2048 |
| Nano-Banana 2, 1:1 | 4 | Imagem de 1024×1024 |
| Retexturização PBR v3.0 | 15 | GLB com cor + metallic/roughness; importação real |
| Retexturização PBR v2.1 | 15 | GLB com cor + metallic/roughness; importação real |
| Retexturização PBR v2.0 | 15 | GLB com cor + metallic/roughness; importação real |
| v3.0 Flash com as quatro imagens do Pro | 5 | GLB de 541.890 triângulos; importação real |

PBR retornou duas imagens por modelo, sem mapas normal/AO nesses resultados. Não se afirma que todos os mapas possíveis tenham sido produzidos. As seis gerações de geometria desta rodada omitiram texturas intencionalmente; geração com textura já constava da primeira matriz.

Verificações adicionais: 31 arquivos locais com cabeçalhos GLB/STL, integridade ZIP (3MF/USDZ) ou referências glTF conferidos; 27 arquivos de nuvem decodificados/conferidos, com SHA-256. Texturas e imagens foram abertas pelo Blender. Quantidade de polígonos não é promessa de contagem exata e não certifica impressão sem reparos.

## Testes automatizados

89 testes unitários aprovados, com warnings como erros. Oito regressões adicionais passaram em Blender real: exportação selecionada, exportação completa, limpeza após falha de exportação, divisão loose, divisão material, append de BLEND, weld=never e atualização das dimensões após reparar uma malha com buraco e vértice solto.

```bash
PYTHONPATH=src python3 -W error -m unittest discover -s tests -v
PYTHONPATH=src python3 -m unittest tests/integration_scope_regressions.py -v
```

A segunda suíte exige Blender já instalado e usa um diretório temporário próprio. Nenhuma dessas suítes chama geração paga.

## Limites explícitos

- O seletor nativo de estilos 2D está impedido por incompatibilidade do serviço OAuth. O schema aceita slugs como `stone-sculpture` e `urban-art`; submissões reais desses dois valores foram rejeitadas com `GATEWAY_REJECTED`, código 1003, sem tarefa aceita e sem débito observado. Os outros três estilos não foram submetidos para repetir a mesma incompatibilidade.
- A configuração pública do frontend usa IDs numéricos 1–5 para os estilos; OAuth rejeita tanto número 1 quanto string "1" na validação de entrada. Isso indica divergência de contrato; não prova a causa interna do código 1003. Não há conversão local compatível demonstrada. Nenhuma chamada paga é repetida automaticamente.
- Descrever o estilo no prompt com o campo `style` omitido foi executado como alternativa explícita. Isso NÃO valida o seletor nativo. Os presets livres de edição/upscale/remoção de marca também não têm cobertura real nesta rodada.
- A licença pública CC-BY não foi usada para publicar ativos; os testes pagos mantiveram licença privada.
- Os formatos legados de saída no servidor não foram todos gerados; foram validadas as conversões locais. Os cinco modelos 2D foram exercitados em geração; não foi repetida toda edição e todo multiview em cada modelo.
- Instalação limpa, Windows/Linux, outros clientes gráficos, todos os fatiadores, G-code, impressão e bordado físicos continuam fora da evidência. Não se instala software para completar esses itens sem autorização.
- Faixas numéricas, entradas adversariais arbitrárias, todas as combinações de parâmetros e qualidade artística universal não são exaustivamente cobertas.

Referência pública consultada sem navegador: [configuração de imagens do Hi3D](https://www.hi3d.ai/aigc/api/image-task/client-config). Configurações e preços são observações da data, não garantias futuras.
