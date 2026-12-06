function result = measureEndurance(cfg)
% Time EchoFrame and the writer on random RF of the exact size of a sequence.
%
% Builds the sequence and the EchoFrame structs exactly as acquisition does
% (without VSX or hardware), initializes `echoframe_mex` with the same storage
% specifications and environment, and pushes ensembles of random RF through
% `process` in a closed loop for a volume of data. The wall-clock time of every
% call is returned. Interpreting them (settled rate, receive-ring replay, verdict)
% is done in Python by `effusive.endurance`.
%
% The RF is a static scatterer pattern modulated slowly over the repeats plus noise,
% with a fresh pattern per buffer of a small pool, so that neither a page cache nor
% compression flatters the drive. Valid continuous hardware time tags are written in
% place into every ensemble. The beamforming and PDI time does not depend on the
% data; all-zero data would be misleading, since untouched zero pages make the
% host-to-device copy look faster.
%
% Parameters
% ----------
% cfg : struct
%     Sequence and run configuration, as decoded from JSON.
%
%     Sequence (the keys of `matlab_worker`): `probeName`, `transmitFrequency`,
%     `txrxPeriodUs`, `transmitPulseLength`, `nTransmissions`, `nRepeats`,
%     `planewaveOpeningAngle`, `desiredEndDepthMm`, `soundSpeed`, `voltage`,
%     `tgcGain`, `tgcControlPoints`, `transmitAperturePercentage`,
%     `receiveAperturePercentage`, `samplingMode`.
%
%     Run: `storagePath` (folder on the drive under test), `saveRF`, `saveBF`,
%     `savePDI`, `saveRFTimeTag` (logical), `enduranceGiB` (volume to write,
%     default 100), `maxEnsembles` (default Inf), `poolSize` (default 3),
%     `rfAmplitude` (default 2000), `noiseStd` (default 40), `resultFile` (JSON
%     output, optional).
%
% Returns
% -------
% result : struct
%     `serviceS` (seconds in `process` per ensemble), `writeLatencyS` (mean RF write
%     latency), `bytesPerEnsemble` (all saved streams), `bytes` (per saved stream),
%     `rfBytes` (RF acquired per ensemble, saved or not), `periodS`, `nBuffers` (receive ring depth), `ensembles`, `timeTags`
%     (checked, corrupted, delayed) and `streams`.
%
% Notes
% -----
% The setup mirrors `effusive.napari.setup`. Keep the two in step when the EchoFrame
% initialization changes.

    arguments
        cfg (1, 1) struct
    end

    cfg = withDefaults(cfg);
    G = 2^30;

    %% The sequence, as acquisition builds it.
    sequence = effusive.sequences.configurePowerDopplerSequence( ...
        cfg.probeName, ...
        txrxPeriodUs=cfg.txrxPeriodUs, ...
        transmitPulseLength=cfg.transmitPulseLength, ...
        transmitFrequency=cfg.transmitFrequency, ...
        transmitAperturePercentage=cfg.transmitAperturePercentage, ...
        receiveAperturePercentage=cfg.receiveAperturePercentage, ...
        desiredEndDepthMm=cfg.desiredEndDepthMm, ...
        c0=cfg.soundSpeed, ...
        nTransmissions=cfg.nTransmissions, ...
        nRepeats=cfg.nRepeats, ...
        planewaveOpeningAngle=cfg.planewaveOpeningAngle, ...
        samplingMode=cfg.samplingMode, ...
        tgcGain=cfg.tgcGain, ...
        tgcControlPoints=cfg.tgcControlPoints, ...
        initialTransmitVoltage=cfg.voltage);
    Resource = sequence.Resource;
    Trans = sequence.Trans;
    TX = sequence.TX;
    Receive = sequence.Receive;
    ProbeSpec = sequence.ProbeSpec;
    TransmitSpec = sequence.TransmitSpec;
    ReceiveSpec = sequence.ReceiveSpec;
    ReconSpec = sequence.ReconSpec;
    ReceiveSpec.hasTimeTags = true;

    [ProbeSpec, TransmitSpec, ReceiveSpec] = effusive.echoframe.translateVsxToEchoFrameStructs( ...
        Resource, Trans, TX, Receive, ProbeSpec, TransmitSpec, ReceiveSpec);

    ReconSpec.cropBF = logical(false);
    ReconSpec.croppingROI = [0; 128; 0; 128];
    ReconSpec.method = 'Fourier';
    ReconSpec.bfDataType = 'complex single';
    ReconSpec.filterFrequencies = logical(false);
    ReconSpec.nDims = 2;
    ReconSpec.getBF = logical(true);
    ReconSpec.getPDI = logical(true);
    ReconSpec.nBuffers = ReceiveSpec.nBuffers;
    [ProbeSpec, ReceiveSpec, ReconSpec] = effusive.echoframe.initializeImageReconstruction( ...
        ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec);

    PDISpec.ensembleSize = ReceiveSpec.nRepeats;
    PDISpec.threshold = single(0.4);
    PDISpec.lowerThreshold = single(0);
    PDISpec.shiftSize = ReceiveSpec.nRepeats;
    PDISpec.cropPDI = logical(false);
    PDISpec.svdMethod = 'Covariance';

    [ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec, PDISpec] = ...
        effusive.echoframe.validateEchoFrameStructs( ...
            ProbeSpec, TransmitSpec, ReceiveSpec, ReconSpec, PDISpec);

    %% What one ensemble is.
    nEvents = double(ReceiveSpec.nTransmissions) * double(ReceiveSpec.nRepeats);
    nSamples = double(ReceiveSpec.nSamples);
    nChannels = double(ReceiveSpec.nChannels);
    nPixels = double(ReconSpec.nz) * double(ReconSpec.nx);
    bytes = struct( ...
        'rf', nSamples * nChannels * nEvents * 2 * cfg.saveRF, ...
        'bf', nPixels * double(ReceiveSpec.nRepeats) * 8 * cfg.saveBF, ...
        'pdi', nPixels * 4 * cfg.savePDI, ...
        'timeTags', nEvents * 8 * cfg.saveRFTimeTag);
    bytesPerEnsemble = bytes.rf + bytes.bf + bytes.pdi + bytes.timeTags;
    if bytesPerEnsemble <= 0
        error('effusive:benchmark:nothingSaved', ...
            'No stream is saved, so there is nothing to benchmark. Save at least one.');
    end
    periodS = nEvents * cfg.txrxPeriodUs * 1e-6;

    %% How much to write.
    runDir = fullfile(cfg.storagePath, 'effusive_benchmark');
    if ~isfolder(runDir)
        mkdir(runDir);
    end
    cleanupDir = onCleanup(@() removeFolder(runDir));
    freeBytes = double(java.io.File(runDir).getUsableSpace());
    nEnsembles = min(floor(min(cfg.enduranceGiB * G, freeBytes / 2) / bytesPerEnsemble), cfg.maxEnsembles);
    if nEnsembles < 4
        error('effusive:benchmark:noRoom', ...
            ['An ensemble writes %.0f MiB and only %.1f GiB is free under %s, so a ' ...
             'run cannot get past its own warmup.'], ...
            bytesPerEnsemble / 2^20, freeBytes / G, cfg.storagePath);
    end

    %% EchoFrame, initialized as acquisition does.
    StorageSpec = struct( ...
        'storageRootPath', cfg.storagePath, ...
        'folderStoragePath', runDir, ...
        'filePath', runDir, ...
        'fileStem', 'endurance', ...
        'bfFilename', 'endurance_iq', ...
        'pdiFilename', 'endurance_pwd', ...
        'rfFilename', 'endurance_rf', ...
        'rfTimeTagFilename', 'endurance_rftimestamps', ...
        'parameterFilename', 'endurance_seq.mat', ...
        'experimentStoragePath', runDir, ...
        'saveRF', logical(cfg.saveRF), ...
        'saveBF', logical(cfg.saveBF), ...
        'savePDI', logical(cfg.savePDI), ...
        'saveRFTimeTag', logical(cfg.saveRFTimeTag), ...
        'preallocateFullFile', false);
    ExperimentSpec.numberOfPDIsExperiment = nEnsembles;
    ExperimentSpec.updateExperiment = false;

    effusive.echoframe.configureEchoFrameEnvironment();
    [BFStorageSpec, PDIStorageSpec, RFTimeTagStorageSpec, RFStorageSpec] = ...
        effusive.echoframe.configureEchoFrameStorageSpecs( ...
            'init', StorageSpec, ReceiveSpec, ReconSpec, PDISpec, ExperimentSpec, ...
            TransmitSpec, ProbeSpec);
    releaseMex = onCleanup(@() releaseEchoFrame());
    echoframe_mex('init', ReceiveSpec, ReconSpec, PDISpec, ...
        BFStorageSpec, PDIStorageSpec, RFTimeTagStorageSpec, RFStorageSpec);

    %% The RF: a small pool of distinct buffers, cycled.
    rng(20260101, 'twister');
    pool = cell(1, cfg.poolSize);
    for p = 1:cfg.poolSize
        pool{p} = makeRf(nSamples, nChannels, nEvents, double(ReceiveSpec.nTransmissions), ...
            cfg.rfAmplitude, cfg.noiseStd);
    end
    tickS = 25e-6;
    if isfield(ReceiveSpec, 'timeTagTickSeconds')
        tickS = ReceiveSpec.timeTagTickSeconds;
    end
    periodTicks = cfg.txrxPeriodUs * 1e-6 / tickS;
    tagRows = (0:nEvents - 1)' * nSamples + 1;

    %% The run.
    service = zeros(nEnsembles, 1);
    checked = 0; corrupted = 0; delayed = 0;
    progressStep = max(1, ceil(nEnsembles / 100));
    fprintf('[endurance] Progress: 0/%d\n', nEnsembles);
    for k = 1:nEnsembles
        idx = mod(k - 1, cfg.poolSize) + 1;
        % Tags are written in place: the buffer keeps its address, which the pinned
        % host registration relies on, and no copy of the ensemble is made.
        [tagLo, tagHi] = tagWords((k - 1) * nEvents, nEvents, nChannels, periodTicks);
        pool{idx}(tagRows, :) = tagLo;
        pool{idx}(tagRows + 1, :) = tagHi;
        t0 = tic;
        [~, ~] = echoframe_mex('process', pool{idx}, true);
        service(k) = toc(t0);
        try
            report = echoframe_mex('time_tag_report');
            checked = checked + double(report.checked);
            corrupted = corrupted + double(report.corrupted);
            delayed = delayed + double(report.delayed);
        catch
            % A MEX without the time-tag report. The run is unaffected.
        end
        if mod(k, progressStep) == 0 || k == nEnsembles
            fprintf('[endurance] Progress: %d/%d\n', k, nEnsembles);
        end
    end

    storageStats = echoframe_mex('storage_stats');
    writeLatencyS = 0;
    if cfg.saveRF && isfield(storageStats, 'rf')
        writeLatencyS = max(0, storageStats.rf.latencyMeanMs) / 1e3;
    end

    result = struct( ...
        'serviceS', service', ...
        'writeLatencyS', writeLatencyS, ...
        'bytesPerEnsemble', bytesPerEnsemble, ...
        'bytes', bytes, ...
        'rfBytes', nSamples * nChannels * nEvents * 2, ...
        'periodS', periodS, ...
        'nBuffers', double(ReceiveSpec.nBuffers), ...
        'ensembles', nEnsembles, ...
        'timeTags', struct('checked', checked, 'corrupted', corrupted, 'delayed', delayed), ...
        'streams', struct('rf', logical(cfg.saveRF), 'bf', logical(cfg.saveBF), ...
            'pdi', logical(cfg.savePDI), 'timeTags', logical(cfg.saveRFTimeTag)));

    if ~isempty(cfg.resultFile)
        fid = fopen(cfg.resultFile, 'w');
        fwrite(fid, jsonencode(result, PrettyPrint=true));
        fclose(fid);
    end
end


function cfg = withDefaults(cfg)
% Fill the run options and check the ones a run cannot do without.
    required = {'probeName', 'storagePath', 'txrxPeriodUs', 'nTransmissions', 'nRepeats', ...
        'desiredEndDepthMm', 'soundSpeed', 'samplingMode', 'planewaveOpeningAngle'};
    for k = 1:numel(required)
        if ~isfield(cfg, required{k})
            error('effusive:benchmark:missingField', 'cfg.%s is required.', required{k});
        end
    end
    defaults = struct( ...
        'transmitFrequency', NaN, 'transmitPulseLength', 3, 'voltage', 1.6, ...
        'transmitAperturePercentage', 100, 'receiveAperturePercentage', 100, ...
        'tgcGain', 900, 'tgcControlPoints', [], ...
        'saveRF', true, 'saveBF', true, 'savePDI', true, 'saveRFTimeTag', true, ...
        'enduranceGiB', 100, 'maxEnsembles', Inf, 'poolSize', 3, ...
        'rfAmplitude', 2000, 'noiseStd', 40, 'resultFile', '');
    for name = fieldnames(defaults)'
        if ~isfield(cfg, name{1}) || (isempty(cfg.(name{1})) && ~ischar(defaults.(name{1})) && ~strcmp(name{1}, 'tgcControlPoints'))
            cfg.(name{1}) = defaults.(name{1});
        end
    end
    if isempty(cfg.tgcControlPoints)
        cfg.tgcControlPoints = repmat(cfg.tgcGain, 1, 8);
    end
    cfg.tgcControlPoints = double(cfg.tgcControlPoints(:)');
    for name = {'saveRF', 'saveBF', 'savePDI', 'saveRFTimeTag'}
        cfg.(name{1}) = logical(cfg.(name{1}));
    end
    cfg.storagePath = char(cfg.storagePath);
    cfg.resultFile = char(cfg.resultFile);
end


function RF = makeRf(nSamples, nChannels, nEvents, nTransmissions, amplitude, noiseStd)
% One ensemble of RF, [nSamples * nEvents, nChannels] int16. The same scatterers in
% every event, modulated slowly over the repeats like a pulsating vessel, plus noise,
% so the ensemble has one dominant component as real RF does.
    RF = zeros(nEvents * nSamples, nChannels, 'int16');
    base = amplitude * randn(nSamples, nChannels, 'single');
    for e = 0:nEvents - 1
        repeat = floor(e / nTransmissions);
        m = 1 + 0.05 * sin(2 * pi * repeat / 25);
        RF(e * nSamples + (1:nSamples), :) = ...
            int16(base * m + noiseStd * randn(nSamples, nChannels, 'single'));
    end
end


function [lo, hi] = tagWords(firstEvent, nEvents, nChannels, periodTicks)
% The low and high words of valid, continuous hardware time tags, one per event,
% repeated over the channels: a 32-bit counter, low word first, the same on every
% channel, as the hardware writes it into the first two samples of an event.
    g = firstEvent + (0:nEvents - 1)';
    ticks = mod(floor(g * periodTicks), 2^32);
    lo = repmat(typecast(uint16(mod(ticks, 65536)), 'int16'), 1, nChannels);
    hi = repmat(typecast(uint16(floor(ticks / 65536)), 'int16'), 1, nChannels);
end


function releaseEchoFrame()
% Close the storage files, then drop the module. `clear mex` alone is not enough:
% echoframe_mex locks itself, so the storage handles stay open and the files cannot be
% removed. `destroy` closes them, and it is guarded because a run that never got as far
% as initializing has nothing to destroy.
    try
        echoframe_mex('destroy');
    catch
    end
    clear mex
end


function removeFolder(folder)
% Best-effort recursive remove of the benchmark files: retries briefly, then warns.
    if ~isfolder(folder)
        return
    end
    msg = '';
    for attempt = 1:5
        [ok, msg] = rmdir(folder, 's');
        if ok
            return
        end
        pause(0.3);
    end
    warning('effusive:benchmark:cleanup', 'Could not remove %s (%s).', folder, strtrim(msg));
end
