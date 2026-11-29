# Checagem individual das 60 ferramentas — Hi3D Studio 1.3.4

Registro histórico desta checagem. A [consolidação real da 1.3.5](validation-real-1.3.5.md)
acrescenta autenticação e fluxos pagos reais, sem contar os mocks abaixo como
validação remota e sem reclassificar retroativamente esta execução.

Data: 29/11/2026. **60 nomes com evidência individual: 40 operações locais reais,
12 ferramentas cloud com consultas gratuitas reais e 8 ferramentas pagas/auth
com simulação offline.** Isso não equivale a 60 operações remotas completas nem
a todas as combinações de opções. Nenhum crédito foi gasto nesta checagem.

As ferramentas locais foram chamadas por JSON-RPC `tools/call` no executável
instalado, em processo novo: **79 chamadas, 16 testes de integração e um teste
adicional de bordado**, sem falhas. Blender 5.3.0 executou geometria, rig,
Cycles Metal/CPU, bake, exportações e animação; houve inferência neural real.
Fixtures ficaram em diretório temporário, e a cena/modelo originais mantiveram
seus hashes. PNGs preservados foram verificados e inspecionados. Os 39 itens no
manifesto incluem entradas, tiles e frames; não são 39 testes independentes.

A suíte offline instalada passou **193 testes**. Um subconjunto instrumentado
executou **94 chamadas aos 20 handlers cloud em 132 testes**, com rede negada.
Esses 132 fazem parte dos 193, não são somados a eles. Três agentes GPT-6 Astra
fizeram a revisão local, a conferência independente da instalação/offline e as
consultas cloud. Os 22 módulos instalados coincidiram com o código publicado.

## Matriz

“Local real” e “gratuita real” significam o escopo da coluna Verificação. “Offline”
significa handlers originais com dependências externas simuladas; não é prova
de cobrança ou sucesso remoto. As operações reais anteriores de imagem estão
separadas no [relatório de presets nativos](native-image-route-1.3.4.md).

| Ferramenta | Evidência desta checagem | Verificação / limite principal |
| --- | --- | --- |
| `who_am_i` | chamada real gratuita | Identidade OAuth/web da conta em uso conferida; complemento Blender isolado pelo guard |
| `balance` | chamada real gratuita | Saldo consultado antes/depois e confirmado inalterado; valor privado omitido |
| `auth_login_web` | simulação offline/mocks | Handler original com bridge mock; delegação de login verificada |
| `oauth_status` | chamada real gratuita | Estado de conexão real consultado |
| `oauth_login` | simulação offline/mocks | Handler original com OAuth mock; nenhuma autenticação real |
| `oauth_logout` | simulação offline/mocks | Handler original com OAuth mock; conta não desconectada |
| `get_capabilities` | chamada real gratuita | Capacidades reais do serviço recebidas |
| `quote_generation` | chamada real gratuita | Cotação OAuth 3D real de imagem existente; sem create |
| `create_generation` | simulação offline/mocks | Confirmação, quote e delegação de criação testados offline |
| `quote_image_generation` | chamada real gratuita | Cotações reais OAuth e web_native; sem geração |
| `generate_image` | simulação offline/mocks | Submissão e tratamento de erro testados offline; cinco presets reais na checagem anterior 1.3.4 |
| `edit_image` | simulação offline/mocks | Handler EDIT/refências testado offline; edição real na checagem anterior 1.3.4 |
| `list_tasks` | chamada real gratuita | Histórico real consultado |
| `oauth_get_task` | chamada real gratuita | Consulta real de tarefa concluída |
| `get_task_outputs` | chamada real gratuita | Links/outputs reais de tarefa existente |
| `image_to_3d` | simulação offline/mocks | Delegação web e bloqueio de identidade divergente testados offline |
| `retexture_model` | chamada real gratuita | Referência por ID recusada; mesh+image locais cotados por 15, submitted=false |
| `query_task` | chamada real gratuita | Consulta real de tarefa 3D existente |
| `download_asset` | chamada real gratuita | PNG existente baixado e verificado sem gerar outro ativo |
| `text_to_3d` | simulação offline/mocks | Pipeline offline, confirmação, preservação de IDs e ausência de retry |
| `depth_setup` | operação local real | Status do ambiente neural existente; inferência real em image_to_relief |
| `image_to_relief` | operação local real | Relevo por luminância e neural; STL criado e malha fechada |
| `split_model` | operação local real | Cortes planar pin/dovetail e preview; dois encaixes nas regiões sólidas |
| `multicolor_model` | operação local real | Paleta e 3MF single/by_material; materiais preservados na reimportação |
| `retopology` | operação local real | Voxel e Quad; geometria de saída validada |
| `image_to_embroidery` | operação local real | DST com cabeçalho LA:, tamanho >512 bytes e preview inspecionado |
| `convert_mesh` | operação local real | GLB para STL com reparo e escala 80 mm |
| `send_to_slicer` | operação local real | list_only executado; nenhum fatiador encontrado |
| `blender_status` | operação local real | Blender 5.3.0 detectado no ambiente e workspace temporário |
| `blender_doctor` | operação local real | Cycles Metal real, PNG, GLB e 3MF verificados |
| `blender_load` | operação local real | Reimportação real de 3MF com materiais |
| `blender_inspect` | operação local real | Topologia, limites, materiais, objetos e modificadores conferidos |
| `blender_run_script` | operação local real | Construção de fixtures sintéticas e execução real de bpy/bmesh |
| `blender_render_preview` | operação local real | PNG real CPU; estrutura PNG validada |
| `blender_render_contact_sheet` | operação local real | Quatro vistas reais com overhangs, imagem inspecionada |
| `blender_export` | operação local real | GLB real usado na conversão posterior |
| `blender_export_3mf` | operação local real | 3MF real white_model |
| `blender_render_turntable` | operação local real | Seis frames Cycles Metal e MP4 ffmpeg >1000 bytes; preview inspecionado |
| `blender_maker_preset` | operação local real | Keychain e fridge_magnet com auditoria |
| `blender_session` | operação local real | Save/open de cena sintética, nomes dos objetos preservados |
| `blender_checkpoint` | operação local real | Listagem real; sem criação de backup |
| `blender_scale_to_size` | operação local real | Dimensão resultante 120 mm conferida |
| `blender_center` | operação local real | Assentamento Z=0 e origem verificados |
| `blender_transform` | operação local real | Rotação de objeto quaternion validada |
| `blender_decimate` | operação local real | Faces diminuíram e objeto vizinho preservado |
| `blender_repair` | operação local real | Furo e vértice solto corrigidos; zero boundary edges |
| `blender_split_loose` | operação local real | Duas ilhas recuperadas após união |
| `blender_join` | operação local real | Dois objetos unidos e nomes conferidos |
| `blender_delete_objects` | operação local real | Somente vizinho sintético removido; alvo preservado |
| `blender_apply_modifiers` | operação local real | Modificador aplicado e lista resultante vazia |
| `blender_hollow` | operação local real | Casca e furo de drenagem produzidos |
| `blender_print_audit` | operação local real | Volume positivo, malha fechada e encaixe na impressora |
| `blender_add_base` | operação local real | Base bevel criada e nome verificado |
| `blender_boolean` | operação local real | União real de cubo e esfera |
| `blender_sculpt_smooth` | operação local real | Suavização laplaciana real de Suzanne |
| `blender_lay_flat` | operação local real | Assentamento real antes da exportação |
| `blender_uv_bake` | operação local real | UV e bake DIFFUSE geraram PNG não vazio |
| `blender_lod_chain` | operação local real | Três níveis GLB criados |
| `blender_auto_rig` | operação local real | Humanoide sintético:21 bones,516/516 vértices ponderados,GLB com rig |
| `blender_pose_rig` | operação local real | Pose wave aplicada/baked e armature removida conforme pedido |

## Limites que permanecem explícitos

- `blender_checkpoint`: apenas listagem; sem save/restore/delete para não criar
  backups. `send_to_slicer`: apenas detecção; nenhum slicer instalado, portanto
  envio/lançamento não comprovados. Nenhum aplicativo foi instalado.
- `depth_setup`: estado do ambiente preexistente; não instalação limpa. O
  relevo neural foi executado. O harness publicável força modo offline e bloqueia
  setup no processo filho, preservando a execução real com pesos já em cache.
- Login/logout, create_generation, generate_image, edit_image, image_to_3d e
  text_to_3d foram exercitados offline nesta checagem para preservar conta/saldo.
  Os testes pagos anteriores não são contados como novos envios.
- Retexturização por referência teve INPUT_REJECTED. A alternativa gratuita com
  GLB/PNG locais retornou cotação 15 e submitted=false; nada foi submetido. Não
  se declara correção da rejeição da referência no serviço.
- Os calls gratuitos usam handlers reais no pacote instalado, com guardas para
  impedir métodos pagos e alteração de autenticação; em who_am_i, apenas o
  complemento de prontidão Blender foi substituído para impedir sua inicialização.
  A identidade da conta e as respostas cloud são reais.
- O catálogo instalado em processo novo possui 60 ferramentas e os schemas da
  1.3.4. A conexão antiga do Codex manteve o schema anterior; não havia uma ação
  de reconexão exposta nas ferramentas disponíveis nem em `codex mcp`. Executar
  stdio novo não é reconectar aquela conexão. Não houve reinício forçado do app,
  alteração de banco de dados ou controle visual para contornar esse limite.
- O erro 1003 do gateway OAuth não foi corrigido no provedor. Presets nativos
  funcionam no Studio pela rota explícita web_native validada anteriormente.
- Não se promete ausência universal de bugs ou qualidade artística perfeita.

## Reprodução local sem cobrança

Com o pacote e dependências locais já instalados:

```sh
python -I tests/integration_stdio_local_tools.py --report-dir /tmp/hi3d-local-evidence
python -I -W error -m unittest discover -s tests -v
```

O primeiro comando usa o Python instalado, MCP stdio e workspace temporário;
não precisa de login e não permite chamadas cloud, instalação neural, lançamento
de slicer ou criação de checkpoints. Ele reutiliza asserts das integrações,
valida o cabeçalho DST e só registra limpeza após remover o workspace. Os
artefatos temporários são removidos; JSONs de evidência e previews ficam no
report-dir escolhido. O segundo comando executa a suíte offline; não requer
Blender em execução. Não substitui os testes reais por apenas listar schemas.

Esta publicação acrescenta o harness reproduzível e a matriz; não modifica o
código de produção nem inventa novas correções de serviço.
