import sqlite3
from datetime import datetime
import math
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
DB_NAME = "estacionamento.db"

# --- CONFIGURAÇÃO DE TARIFAS (Regras de Negócio) ---
TARIFAS = {
    "hora": 10.00,      # R$ 10,00 por hora (ou fração)
    "diaria": 45.00,    # R$ 45,00 período único até 24h
    "mensal": 350.00,   # R$ 350,00 plano mensal
    "anual": 3600.00    # R$ 3600,00 plano anual
}

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()

    # 1. Tabela de Clientes (com histórico de criação)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            cpf TEXT UNIQUE NOT NULL,
            telefone TEXT,
            plano TEXT DEFAULT 'Avulso',
            criado_em DATETIME NOT NULL
        )
    ''')

    # 2. Tabela de Veículos (com histórico de criação)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS veiculos (
            placa TEXT PRIMARY KEY,
            marca_modelo TEXT NOT NULL,
            cor TEXT,
            tipo TEXT NOT NULL,       -- Carro, Moto, Caminhonete
            tamanho TEXT NOT NULL,    -- Pequeno, Médio, Grande
            ano INTEGER,
            cliente_id INTEGER,
            criado_em DATETIME NOT NULL,
            FOREIGN KEY (cliente_id) REFERENCES clientes(id)
        )
    ''')

    # 3. Tabela de Vagas
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS vagas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero TEXT UNIQUE NOT NULL,
            tipo TEXT NOT NULL,       -- Normal, Preferencial, Moto, Grande
            status TEXT DEFAULT 'Livre' -- Livre, Ocupada
        )
    ''')

    # 4. Tabela de Movimentações (Entradas, Saídas e Financeiro)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS movimentacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            placa TEXT NOT NULL,
            vaga_id INTEGER NOT NULL,
            modalidade_cobranca TEXT NOT NULL, -- hora, diaria, mensal, anual
            entrada DATETIME NOT NULL,
            saida DATETIME,
            valor_pago REAL DEFAULT 0.0,
            status TEXT DEFAULT 'Ativo', -- Ativo, Finalizado
            FOREIGN KEY (placa) REFERENCES veiculos(placa),
            FOREIGN KEY (vaga_id) REFERENCES vagas(id)
        )
    ''')

    # Popula vagas iniciais caso o banco esteja vazio
    cursor.execute("SELECT COUNT(*) as total FROM vagas")
    if cursor.fetchone()['total'] == 0:
        vagas_iniciais = [
            ('A01', 'Preferencial'), ('A02', 'Preferencial'),
            ('B01', 'Normal'), ('B02', 'Normal'), ('B03', 'Normal'), ('B04', 'Normal'),
            ('C01', 'Grande'), ('C02', 'Grande'),
            ('M01', 'Moto'), ('M02', 'Moto')
        ]
        cursor.executemany("INSERT INTO vagas (numero, tipo) VALUES (?, ?)", vagas_iniciais)

    conn.commit()
    conn.close()

# --- ROTAS DE INTERFACE ---
@app.route('/')
def index():
    return render_template('index.html', tarifas=TARIFAS)

# --- ROTAS DA API (REST) ---

# 1. Listar Vagas e Status
@app.route('/api/vagas', methods=['GET'])
def listar_vagas():
    conn = get_db()
    vagas = conn.execute('''
        SELECT v.*, m.placa, m.entrada, m.modalidade_cobranca, m.id as mov_id
        FROM vagas v
        LEFT JOIN movimentacoes m ON v.id = m.vaga_id AND m.status = 'Ativo'
        ORDER BY v.numero
    ''').fetchall()
    conn.close()
    return jsonify([dict(row) for row in vagas])

# 2. Cadastrar Cliente e Veículo
@app.route('/api/cadastros', methods=['POST'])
def cadastrar_cliente_veiculo():
    data = request.json
    conn = get_db()
    cursor = conn.cursor()
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    try:
        cliente_id = None
        if data.get('nome') and data.get('cpf'):
            cursor.execute('''
                INSERT INTO clientes (nome, cpf, telefone, plano, criado_em)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cpf) DO UPDATE SET 
                    nome=excluded.nome, 
                    telefone=excluded.telefone, 
                    plano=excluded.plano
            ''', (data['nome'], data['cpf'], data.get('telefone', ''), data.get('plano', 'Avulso'), agora))
            
            cliente = cursor.execute("SELECT id FROM clientes WHERE cpf = ?", (data['cpf'],)).fetchone()
            cliente_id = cliente['id']

        placa = data['placa'].upper().replace('-', '').strip()
        cursor.execute('''
            INSERT INTO veiculos (placa, marca_modelo, cor, tipo, tamanho, ano, cliente_id, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(placa) DO UPDATE SET 
                marca_modelo=excluded.marca_modelo, 
                cor=excluded.cor, 
                tipo=excluded.tipo, 
                tamanho=excluded.tamanho, 
                ano=excluded.ano, 
                cliente_id=excluded.cliente_id
        ''', (placa, data['marca_modelo'], data['cor'], data['tipo'], data['tamanho'], data['ano'], cliente_id, agora))

        conn.commit()
        return jsonify({"mensagem": "Cadastro realizado com sucesso!"}), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"erro": str(e)}), 400
    finally:
        conn.close()

# 3. Listar Clientes e Veículos
@app.route('/api/veiculos', methods=['GET'])
def listar_veiculos():
    conn = get_db()
    rows = conn.execute('''
        SELECT v.*, c.nome as cliente_nome, c.cpf, c.plano, c.criado_em as cliente_criado_em
        FROM veiculos v 
        LEFT JOIN clientes c ON v.cliente_id = c.id
        ORDER BY v.criado_em DESC
    ''').fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# 4. Registrar Entrada de Veículo na Vaga
@app.route('/api/entrada', methods=['POST'])
def registrar_entrada():
    data = request.json
    placa = data['placa'].upper().replace('-', '').strip()
    vaga_id = data['vaga_id']
    modalidade = data['modalidade']
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_db()
    cursor = conn.cursor()

    # Verifica se veículo existe; se não existir, cria um cadastro rápido com criado_em
    veiculo = cursor.execute("SELECT * FROM veiculos WHERE placa = ?", (placa,)).fetchone()
    if not veiculo:
        cursor.execute('''
            INSERT INTO veiculos (placa, marca_modelo, cor, tipo, tamanho, ano, criado_em)
            VALUES (?, 'Não Informado', 'Não Informada', 'Carro', 'Médio', 2020, ?)
        ''', (placa, agora))

    # Verifica se a placa já está estacionada
    ativo = cursor.execute("SELECT * FROM movimentacoes WHERE placa = ? AND status = 'Ativo'", (placa,)).fetchone()
    if ativo:
        conn.close()
        return jsonify({"erro": "Este veículo já se encontra estacionado!"}), 400

    # Verifica se a vaga está livre
    vaga = cursor.execute("SELECT * FROM vagas WHERE id = ? AND status = 'Livre'", (vaga_id,)).fetchone()
    if not vaga:
        conn.close()
        return jsonify({"erro": "Vaga indisponível ou inexistente!"}), 400

    cursor.execute('''
        INSERT INTO movimentacoes (placa, vaga_id, modalidade_cobranca, entrada, status)
        VALUES (?, ?, ?, ?, 'Ativo')
    ''', (placa, vaga_id, modalidade, agora))

    cursor.execute("UPDATE vagas SET status = 'Ocupada' WHERE id = ?", (vaga_id,))
    conn.commit()
    conn.close()
    return jsonify({"mensagem": f"Entrada registrada na vaga {vaga['numero']}!"})

# 5. Registrar Saída e Calcular Valor
@app.route('/api/saida/<int:mov_id>', methods=['POST'])
def registrar_saida(mov_id):
    conn = get_db()
    cursor = conn.cursor()

    mov = cursor.execute("SELECT * FROM movimentacoes WHERE id = ? AND status = 'Ativo'", (mov_id,)).fetchone()
    if not mov:
        conn.close()
        return jsonify({"erro": "Movimentação não encontrada."}), 404

    entrada_dt = datetime.strptime(mov['entrada'], "%Y-%m-%d %H:%M:%S")
    saida_dt = datetime.now()
    duracao_horas = (saida_dt - entrada_dt).total_seconds() / 3600.0

    modalidade = mov['modalidade_cobranca']
    if modalidade == 'hora':
        horas_cobradas = max(1, math.ceil(duracao_horas))
        valor = horas_cobradas * TARIFAS['hora']
    elif modalidade == 'diaria':
        dias = max(1, math.ceil(duracao_horas / 24.0))
        valor = dias * TARIFAS['diaria']
    elif modalidade == 'mensal':
        valor = TARIFAS['mensal']
    elif modalidade == 'anual':
        valor = TARIFAS['anual']
    else:
        valor = TARIFAS['hora']

    saida_str = saida_dt.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute('''
        UPDATE movimentacoes 
        SET saida = ?, valor_pago = ?, status = 'Finalizado'
        WHERE id = ?
    ''', (saida_str, valor, mov_id))

    cursor.execute("UPDATE vagas SET status = 'Livre' WHERE id = ?", (mov['vaga_id'],))
    conn.commit()
    conn.close()

    return jsonify({
        "mensagem": "Saída registrada com sucesso!",
        "placa": mov['placa'],
        "tempo_horas": round(duracao_horas, 2),
        "valor_pago": valor
    })

# 6. Relatórios Gerenciais
@app.route('/api/relatorios', methods=['GET'])
def gerar_relatorios():
    conn = get_db()
    
    faturamento_total = conn.execute("SELECT COALESCE(SUM(valor_pago), 0) as total FROM movimentacoes WHERE status = 'Finalizado'").fetchone()['total']
    total_atendimentos = conn.execute("SELECT COUNT(*) as qtd FROM movimentacoes WHERE status = 'Finalizado'").fetchone()['qtd']
    vagas_livres = conn.execute("SELECT COUNT(*) as qtd FROM vagas WHERE status = 'Livre'").fetchone()['qtd']
    vagas_ocupadas = conn.execute("SELECT COUNT(*) as qtd FROM vagas WHERE status = 'Ocupada'").fetchone()['qtd']

    historico = conn.execute('''
        SELECT m.*, v.numero as vaga_numero, ve.marca_modelo, ve.tipo
        FROM movimentacoes m
        JOIN vagas v ON m.vaga_id = v.id
        LEFT JOIN veiculos ve ON m.placa = ve.placa
        ORDER BY m.id DESC LIMIT 20
    ''').fetchall()

    conn.close()
    return jsonify({
        "faturamento_total": faturamento_total,
        "total_atendimentos": total_atendimentos,
        "vagas_livres": vagas_livres,
        "vagas_ocupadas": vagas_ocupadas,
        "historico": [dict(h) for h in historico]
    })

if __name__ == '__main__':
    init_db()
    app.run(debug=True, port=5000)