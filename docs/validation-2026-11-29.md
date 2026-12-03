# Validação operacional e limitações — 29/11/2026

A [checagem individual atual da versão 1.3.4](validation-60-tools-1.3.4.md)
distingue 40 operações locais reais, 12 consultas gratuitas e 8 verificações
offline. A matriz abaixo preserva o registro histórico anterior.

A [revalidação independente](revalidation-2026-11-29.md) registra a repetição das
suítes existentes, a correspondência do pacote instalado com o código publicado
e o CI. Não repete as operações pagas nem amplia a cobertura da matriz abaixo.

Ambiente observado: macOS, Python 3.14, Blender 5.3.0 e CLI Hi3D 2.1.2. Codex executou 57 ferramentas pelo MCP nativo. Para preservar as sessões principais, as três ferramentas de autenticação do mesmo registro foram executadas por JSON-RPC tools/call em MCP stdio real, em processo separado, com OAuth real, Keychain temporário e HI3D_CONFIG_DIR temporário; não houve mock nesses testes. O catálogo isolado também retornou exatamente 60 ferramentas. A implementação do fallback também foi exercitada na instalação configurada no Antigravity; não é uma validação de UI de todos os clientes anunciados.

## Correções verificadas

- Consultas antigas com 5xx no CLI usam o leitor remoto de registros concluídos do próprio Studio. Confere tarefa e proprietário, faz somente GET, recusa redirects e não modifica o CLI. Resultado identifica query_source=studio_live_record e cache_used=false. Validado em duas tarefas históricas. Tarefas novas também foram consultadas e baixadas, incluindo geração nova pelo CLI.
- OAuth permanece a rota preferida para conta, saldo, 3D, 2D e retexturização. Erros 502/503/504 do OAuth têm recuperação local explicitamente marcada como cached/degraded quando houver evidência válida. O fallback remoto do CLI é uma rota distinta; não se afirma corrigir o servidor OAuth.
- Retexturização usa quote_texture/create_texture por OAuth, confirmação e bloqueio de repetição por cotação. Submissões create_* não são repetidas automaticamente após erro HTTP ambíguo.
- Separação de partes soltas mantém vizinhos intactos durante renomeação e filtragem.
- Exportações de relevo e multicolor incluem somente os objetos produzidos/processados.
- Auditoria do maker preset mede explicitamente o objeto alvo; uma base separada não entra nessa auditoria.

## Validação automatizada

89 testes unitários passaram com warnings tratados como erros:

    PYTHONPATH=src python3 -W error -m unittest discover -s tests -v

Os testes offline não substituem as operações reais da matriz. Há regressões para conta divergente, erro estruturado, consultas remotas, bloqueio de retry pago, retexturização, recuperação por hash e escopo de divisão de malhas. Nenhum teste unitário chama geração paga.

## Limitações e dependências

- A matriz confirma pelo menos uma operação real por ferramenta, não todos os formatos, presets, conectores, plataformas ou combinações de opções.
- Autenticação isolada usa MCP stdio real com os mesmos handlers registrados, em conexão separada da conexão nativa do cliente; os logins exigem autorização no navegador quando não há consentimento reutilizável.
- O fallback remoto depende da sessão web da mesma conta, do formato de perfil do CLI e do endpoint de registros do provedor. Somente registros concluídos com proprietário e GLB verificáveis podem ser recuperados por essa rota. Não substitui estado ao vivo de tarefas ainda em processamento.
- O serviço pode recusar uma referência remota antiga na cotação de textura com INPUT_REJECTED. Upload direto do modelo e imagem foi validado como alternativa; nenhuma submissão paga foi repetida para contornar isso.
- Consulta de sucesso não garante contagem exata de faces. A geração legada solicitou 2 milhões e retornou 1.983.446; a geração multiview anterior retornou 2.000.000.
- Preços podem mudar. Na rodada de fechamento: geometria Quality 30, texto→3D 4+5, textura sem PBR 10 e imagens adicionais 3+4+4, total 60 créditos aferido no saldo.
- send_to_slicer abre um arquivo em aplicativo já instalado; não instala fatiadores. O lançamento real de um 3MF foi confirmado com OrcaSlicer. Fatiamento, G-code e impressão física não foram testados. Instalações de aplicativos/dependências exigem autorização explícita; a instalação temporária usada no teste foi removida.
- depth_setup reutilizou o ambiente neural existente. Inferência real CoreML passou; não foi feito teste de instalação limpa em outros sistemas.
- A rodada inicial usou rig sintético e retopologia voxel. A [validação ampliada de opções](validation-options-2026-11-29.md) acrescenta personagem real, Rigify, Quad/rebake, formatos, presets e mais seis correções locais. Os resultados não garantem qualidade universal.
- Nenhuma conta de produção foi desconectada. Checkpoint de teste continha apenas uma fixture e foi removido; a cena original foi restaurada.

## Matriz — 60 ferramentas Hi3D Studio

29/11/2026. **60 ferramentas com operação real: 57 pelas ferramentas nativas do cliente Codex e 3 ferramentas de autenticação por MCP stdio em processo isolado, com serviços e credenciais reais.** Os três testes isolados não são chamadas ao transporte MCP do cliente Codex. Nenhuma ferramenta depende apenas de mock ou rejeição de entrada nesta classificação. Não é cobertura de todas as combinações de parâmetros.

| Ferramenta | Evidência | Resultado e limite |
|---|---|---|
| `auth_login_web` | Operação real isolada | Login PKCE real com CLI e perfil temporário; mesma identidade confirmada. Handler registrado real, em processo isolado, sem mocks. |
| `balance` | Operação real | Saldo remoto aferido antes/depois; custo confirmado de 60 créditos na rodada de fechamento. |
| `blender_add_base` | Operação real | Base circular local de 2 mm, sem união booleana. |
| `blender_apply_modifiers` | Operação real | Modificador Smooth criado e aplicado. |
| `blender_auto_rig` | Operação real | Rig local de 21 ossos, 100% dos 516 vértices com pesos; GLB com skin validado. |
| `blender_boolean` | Operação real | Diferença booleana real e remoção da ferramenta sintética. |
| `blender_center` | Operação real | Centralização e posicionamento sobre o plano em fixture. |
| `blender_checkpoint` | Operação real | Save, restore e delete reais de cubo sintético; checkpoint removido, nenhum backup da cena do usuário. |
| `blender_decimate` | Operação real | Malha sintética reduzida; achieved_ratio 0,697. |
| `blender_delete_objects` | Operação real | Exclusão real apenas de objeto sintético. |
| `blender_doctor` | Operação real | Render Metal, exportações GLB e 3MF passaram. |
| `blender_export` | Operação real | GLB sintético exportado e reutilizado. |
| `blender_export_3mf` | Operação real | 3MF real, ZIP e entrada de modelo validados. |
| `blender_hollow` | Operação real | Casca de 1 mm e dreno de 3 mm em fixture. |
| `blender_inspect` | Operação real | Inspeção da sessão e do multiview. |
| `blender_join` | Operação real | Duas malhas sintéticas unidas. |
| `blender_lay_flat` | Operação real | Alinhamento real da fixture. |
| `blender_load` | Operação real | GLB multiview importado: 2.000.000 faces, duas texturas 8192². |
| `blender_lod_chain` | Operação real | Três GLBs LOD exportados. |
| `blender_maker_preset` | Operação real | Miniatura 32 mm e base; auditoria corrigida e explicitamente limitada ao modelo alvo. |
| `blender_pose_rig` | Operação real | Pose wave aplicada ao rig sintético. |
| `blender_print_audit` | Operação real | Auditoria real com volume, peso estimado e overhangs. |
| `blender_render_contact_sheet` | Operação real | Contact sheet PNG com duas vistas. |
| `blender_render_preview` | Operação real | PNG real, Cycles CPU. |
| `blender_render_turntable` | Operação real | MP4 real; ferramenta aplicou mínimo de seis frames. |
| `blender_repair` | Operação real | Rotina de reparo executada em fixture; não prova todos os tipos de malha defeituosa. |
| `blender_run_script` | Operação real | Fixtures, abertura de nova janela Blender, regressões e restauração da sessão. |
| `blender_scale_to_size` | Operação real | Dimensionamento real para 50 mm. |
| `blender_sculpt_smooth` | Operação real | Suavização real de malha sintética. |
| `blender_session` | Operação real | Info e reset reais em sessão temporária; cena original restaurada e contagens por objeto conferidas. |
| `blender_split_loose` | Operação real | Falha de escopo corrigida; duas partes retornadas e vizinho preservado. |
| `blender_status` | Operação real | Backend Blender 5.3, Metal e sessão verificados. |
| `blender_transform` | Operação real | Rotação e translação aplicadas em fixture. |
| `blender_uv_bake` | Operação real | Diffuse, normal, AO e roughness gravados em PNG. |
| `convert_mesh` | Operação real | Conversão real GLB para STL com escala, reparo e centralização. |
| `create_generation` | Operação real | Duas gerações reais, frontal e multiview, concluídas; proteção confirmed=false também testada. |
| `depth_setup` | Operação real | Setup executado com ambiente já existente; modelo ONNX confirmado. Inferência neural real com CoreML também concluída. |
| `download_asset` | Operação real | Download real de preview HTTPS, sem geração. |
| `edit_image` | Operação real | Robô azul e três cenas criativas concluídos e baixados; 4 créditos por edição. |
| `generate_image` | Operação real paga | Nano-Banana 2 e Seedream v5.5 geraram imagens reais; preços conferidos por cotações e saldo. |
| `get_capabilities` | Operação real | Capacidades remotas consultadas. |
| `get_task_outputs` | Operação real | Multiview baixado ao vivo, allow_cached=false; GLB validado. |
| `image_to_3d` | Operação real paga | CLI web: v3.0 Quality, geometria 2048, 30 créditos; tarefa concluída, GLB baixado com 1.983.446 faces. |
| `image_to_embroidery` | Operação real | DST real com 311 pontos e quatro cores; preview salvo. |
| `image_to_relief` | Operação real | Luminância e neural CoreML reais; STL neural exportado somente com o relevo, 16.380 triângulos; vizinho excluído. |
| `list_tasks` | Operação real | Histórico remoto consultado; estados listados são explicitamente cached. |
| `multicolor_model` | Operação real | Quantização local e 3MF real; exportação corrigida para excluir vizinhos. |
| `oauth_get_task` | Operação real | Consultas ao vivo de 3D e 2D; imagens baixadas. |
| `oauth_login` | Operação real isolada | OAuth PKCE real; credencial nova em entrada Keychain exclusiva de teste, mesma identidade confirmada. Handler real isolado. |
| `oauth_logout` | Operação real isolada | Logout real removeu a entrada Keychain temporária; leitura posterior confirmou ausência. Credencial principal preservada. |
| `oauth_status` | Operação real | OAuth autenticado e válido; credenciais omitidas. |
| `query_task` | Operação real | Tarefas históricas e multiview consultadas com sucesso; correção Python sem patch CLI. |
| `quote_generation` | Operação real | Cotação real de v3.0 Quality com quatro imagens: 45 créditos. |
| `quote_image_generation` | Operação real | Cotações reais de texto e edição 2D: 4 créditos por imagem; sem cobrança pela cotação. |
| `retexture_model` | Operação real paga | Quote e submit OAuth reais sem PBR, 10 créditos; GLB final com textura incorporada. Referência remota antiga falhou ao baixar; upload direto do GLB funcionou. |
| `retopology` | Operação real | Remesh voxel local de fixture; modo quad/rebake não exercitado. |
| `send_to_slicer` | Operação real | Envio real de 3MF ao OrcaSlicer confirmado pelo sistema. Aplicativo e dados novos removidos após o teste. Nenhum fatiador permanece instalado; não valida fatiamento ou impressão. |
| `split_model` | Operação real | Corte planar em duas partes com pino local e exportação de GLBs; zero créditos. |
| `text_to_3d` | Operação real paga | Pipeline OAuth completo: conceito Nano-Banana 2 (4) + Flash geometria (5); GLB baixado, 885.146 faces. |
| `who_am_i` | Operação real | Conta 01bipo confirmada, assinatura OAuth. |

## Ampliação das opções

Consulte a [rodada ampliada](validation-options-2026-11-29.md): 15 tarefas pagas concluídas, seis correções locais, 89 testes unitários e oito regressões com Blender real. A matriz acima conserva a evidência da rodada inicial; não representa todos os modos atualmente exercitados.
